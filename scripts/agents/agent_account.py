#!/usr/bin/env python3
"""agent-account: lease one of the shared site accounts agent1..agent6 for a computation (owner 2026-11-29).

  agent-account run [--session NAME] [--ttl-min N] [--wait-min N] [--keep-take [MIN]] [--read-only | --production [--publish-revision DIE/CONFIG]] -- <command ...>
      leases a free account, runs <command> with MOTRES_API=https://aerostator.com and MOTRES_AGENT_KEY=<key>
      in ITS environment only, releases the account when the command ends (also on error / Ctrl-C).
  agent-account api PATH      (inside a lease) GET PATH with the leased key and print the answer; --method X for another
                              method, refused under a read-only lease; --json TEXT or --json @FILE sends a body;
                              --out FILE writes the answer there byte for byte (STEP, PDF, xlsx, ZIP) and prints its size and sha256
  agent-account files-check DIE CONFIG ORDER PATH ... [--roles gerber,bom,cpl]     (inside a lease, --read-only is enough) are these files on this computer exactly
                              the files of the order (its id or number)?  Compared by sha256; folders are read whole.  Run it on what goes into a shop's cart, BEFORE it is
                              uploaded: what already lies on the shop's site is not seen.  Exit 0 = the same files, 3 = not, each difference on its own line
  agent-account status        who holds which account, since when
  agent-account release NAME  free a stuck lease (only your own session, or one past its TTL); a run that still goes on is ended first

TIME LIMIT (--ttl-min, 180): it does not end a run and does not give its account away.  An account is busy as long as the run or the command it started is there; past the
limit any session may end it with ``release``.  (Until 2026-12-24 the account was leased again after the limit while the first command still worked with it: 7 Dec, 22 Dec.)

Keys: ~/.config/motres/agent_keys/agentN.key (one line, put there by the OWNER; never print, copy or log them).
If every account is busy longer than --wait-min (default 10), exit 75: use a batch job (motres-agent-job) instead.

TAKES (owner 2026-12-05, bug reported by US . ferrite): an account may hold only a few motors at the site (take_limit), and a take outlives the lease that
made it.  So a free account whose open takes belong to ANOTHER session is NOT leased (the new session would be stuck with 409 take_limit): the tool asks the site
(GET /api/takes) and skips it, preferring an account that already holds takes of THIS session, then an account with none.  After the command it records which
open takes the account holds for the session (leases.json "holds").  It says which account it gave and which it skipped, and why.  Without an answer
from the site the old rule (first free account) applies, with a warning.

PARKING (owner 2026-12-25: a session comes, does its work, saves, and leaves the account): no account is occupied while no command runs.  When the command ends, the open
takes of the account are PARKED at the site (POST /api/take/{id}/park: the working copy, its results and the unsaved edits are kept), and ``leases.json`` "parks" remembers whose
they are; at the start of the next command of the same --session the tool resumes them on whatever account it got (the last one first).  The take keeps its id, so a script
that sends X-Take-Id changes nothing.  What does not travel with a take is the last solved field of the workspace (a thermal run after an EM run of an EARLIER command):
such a pair belongs into one command, or the first one says ``--keep-take [MIN]`` (30): the take stays on the account, no other session gets it for MIN minutes, and after
that the next one that needs the account parks it.  An open take of another session without that mark (a killed run, an older tool) is parked the same way when no clean account
is free.  A take whose jobs still run at the site is not parked (409 ``job_running``) and its account is skipped as before.  Without --session nothing is resumed by itself: the
tool prints the id.  A site without these routes gets the old behaviour.

UNSAVED WORK (owner 2026-12-06, coordinator): an account's shared workspace can still hold unsaved edits of a finished session; the next POST /api/take then
meets 409 unsaved_work.  So the tool asks the site (GET /api/takes/workspace, with that account's own key) and prefers an account with a CLEAN workspace.  When
only dirty ones are free it leases one anyway and says which machine and which keys are left over (``status`` shows them too); it never discards anything.
Without an answer for an account (older site, no network) that account counts as clean.

READ-ONLY (2026-12-21, coordinator; a thread watcher waited 4 h because every account held parked takes of other sessions): ``run --read-only`` is for
GET-only work.  Take ownership and take_limit do not matter for reads, so it may lease a free account whose open takes belong to another session (it PREFERS
those, and dirty workspaces, so the accounts a writing session can use stay free); it never leases a BUSY account (a live lease of any kind).  The child gets
MOTRES_AGENT_READONLY=1; ``agent-account api`` refuses a non-GET under it (a command that calls the site by itself is on its honour).  A read-only lease
never records or changes "holds" and never makes a take.

PRODUCTION WRITES (2026-12-22, coordinator; a one-minute order write waited because all four accounts held parked takes): ``run --production`` is for writes to a
production's parts, BOM, orders and prices.  Those routes name the die and the configuration in the URL and store under the shared root; they read neither the
account's loaded machine nor a take.  The account is chosen as for --read-only (parked takes do not matter, a BUSY account is never leased, "holds" stay as they
are).  The rule is enforced, not on honour: the command never gets the site key.  MOTRES_API points to a gate on 127.0.0.1 that lives as long as the lease and
MOTRES_AGENT_KEY is a one-lease token for that gate only; the gate forwards what ``production_refusal`` allows (a list of what is allowed, so a new route is closed
until it is added) and answers 403 ``production_lease`` to everything else: takes, die and configuration routes, solves, the specification configuration, members,
and the routes that mail or message a supplier.
UPLOADS (2026-12-23, coordinator; two sessions waited with finished drawings): the same lease may upload a document of a production (POST .../documents, with
``part_id`` to put it on a part), archive one (POST .../documents/{id}/archive), and list, view, upload and change (visibility, part names, note, archive) the 3-D model of a
project (/api/projects/{id}/model3d).  Each is one exact path.  Nothing is deleted this way; sharing a file, publishing a revision, the document's own settings
(internal or not, section, name) and every other project route stay closed.
PROJECT DOCUMENTS (2026-12-23, coordinator): it may also list the documents of a project and upload one, INTERNAL ones only.  The gate reads the upload itself: the form must say
``internal=true`` exactly once and hold nothing but file, folder, revision and internal (``price_restricted`` is refused whatever it says); a form it cannot read to the
last byte is refused.  The site drops ``internal`` without a word when the account is not MOTRES staff, so the gate asks it first.  Archiving stays closed: the site
archives a project document with DELETE only.
DIAGRAMS (2026-12-26, coordinator): the same lease reads the diagrams of a project (tab Schemas) and saves one, PUT .../schemas/{id}, with "internal": true only; a
diagram that is open to everybody already is not saved this way, nor opened, renamed or archived: that takes an ordinary lease.

ONE REVISION (2026-12-23, coordinator): ``--production --publish-revision "<die>/<config>"`` also opens POST .../revisions/preview, POST .../revisions and
PUT .../files/{file_id}/share (the new files go to the categories that saw the old ones) of THAT production.
Publishing tells the supplier (the Discussion and the digest; with ``urgent`` a mail to every member at once), so it needs the owner's yes on the preview's text and is never
part of plain --production.  One publication per lease: after it the gate refuses a second one.  A refusal of the site (4xx) published nothing and does not count; a 5xx or
no answer may have published, so it counts - read the revisions back.  The lease and every publication asked for are written to lease_log.tsv with the session and the production.

THE SITE'S DAILY LIMIT (2026-12-23, coordinator: one watcher used up the 2,000 requests a day of all four accounts).  Every run asked for the takes and for
all four workspaces, and again every 20 s while it waited.  The answers are now kept in ``site_cache.json`` for SITE_TTL_S (5 min) and shared by all sessions;
the wait still looks at the local leases every 20 s, without a request.  A run that may have written forgets what is known of its account's workspace and
asks for the takes again when it ends, every time (a watcher that only reads runs with --read-only).  A read-only or production lease asks for no workspace at all.  An account that answered 429 is not asked again before
its Retry-After (SITE_TTL_S without one); the last known answer is used meanwhile.
"""
import argparse, contextlib, fcntl, hashlib, json, os, re, signal, subprocess, sys, time
from pathlib import Path

ACCOUNTS = [f"agent{n}" for n in range(1, 7)]                   # 5 and 6 since 2026-12-25; an account without a key file is never leased
DOMAIN = "motresres.com"
KEYDIR = Path.home() / ".config/motres/agent_keys"
STATE = Path.home() / "jobs/agent_accounts/leases.json"
LOCK = STATE.with_suffix(".lock")
LOG = STATE.parent / "lease_log.tsv"
SITE_TTL_S = 300                                                # how long an answer of the site is used before it is asked again
PARKED_S = 120                                                  # how long the site may take to load a resumed motor
STOP_S = 10                                                     # how long a command that is told to end may take before it is killed

def _locked(fn):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            st = json.loads(STATE.read_text()) if STATE.exists() else {}
        except Exception:
            st = {}
        out = fn(st)
        tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(st, indent=1)); os.replace(tmp, STATE)
        return out

def _stat(pid):
    """The fields of /proc/PID/stat behind the name (state, parent, ...), or None without such a process; a zombie counts as gone."""
    try:
        f = Path("/proc/%d/stat" % int(pid or 0)).read_text().rpartition(")")[2].split()
    except (OSError, ValueError):
        return None
    return None if f[0] in ("Z", "X") else f

def _started(pid):
    """When the process began.  Together with the pid it names one process; a pid alone is given out again, after a reboot soon."""
    f = _stat(pid)
    return f[19] if f else None

def _alive(lease):
    """Whether the run that leased the account, or the command it started (the run itself may have been killed), is still there."""
    for pid, began in (("pid", "started"), ("child", "child_started")):
        now = _started(lease.get(pid))
        if now is not None and lease.get(began) in (None, now):
            return True
    return False

def _late(lease):
    return time.time() > lease.get("until", 0)

def _family(pid):
    """The process and everything below it, with their start times."""
    below = {}
    for d in os.listdir("/proc"):
        f = _stat(d) if d.isdigit() else None
        if f:
            below.setdefault(int(f[1]), []).append(int(d))
    out, todo = {}, [pid]
    while todo:
        p = todo.pop()
        out[p] = _started(p)
        todo += below.get(p, [])
    return {p: began for p, began in out.items() if began is not None}

def _kill(pid, signum):
    with contextlib.suppress(OSError):
        os.kill(pid, signum)

def _end_command(pid, signum):
    """End the command with everything it started.  A shell that is ended alone leaves its program running, with the key, on an account that is free for the next one."""
    family = _family(pid)
    for p in family:
        if signum != signal.SIGINT:                             # Ctrl-C has reached them already
            _kill(p, signum)
    end = time.monotonic() + STOP_S
    while family and time.monotonic() < end:
        time.sleep(0.1)
        family = {p: began for p, began in family.items() if _started(p) == began}
    for p in family:
        _kill(p, signal.SIGKILL)

def _log(*f):
    with open(LOG, "a") as fh:
        fh.write("\t".join([time.strftime("%Y-%m-%dT%H:%M:%S")] + [str(x) for x in f]) + "\n")

def _cache_file():
    return STATE.parent / "site_cache.json"

def _cache():
    try:
        c = json.loads(_cache_file().read_text())
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}

def _cache_set(section, name, value):
    """One entry of the shared cache (``value`` None = forget it), under the same lock as the leases."""
    def f(_st):
        c = _cache()
        c.setdefault(section, {}).pop(name, None)
        if value is not None:
            c[section][name] = value
        tmp = _cache_file().with_suffix(".cache_tmp"); tmp.write_text(json.dumps(c)); os.replace(tmp, _cache_file())
    _locked(f)

def _fresh(entry):
    return bool(entry) and 0 <= time.time() - entry.get("at", 0) < SITE_TTL_S

def _has_key(acc):
    """The account's key is placed: the file is there and holds a key (an empty file waits for the owner)."""
    kf = KEYDIR / f"{acc}.key"
    try:
        return kf.read_text().strip().startswith("emk_")
    except OSError:
        return False


def _ask(api, path, acc):
    """GET ``path`` with the account's own key, or None: no key, no answer, or the account waits out a 429.  Never prints or logs a key."""
    import urllib.error, urllib.request
    kf = KEYDIR / f"{acc}.key"
    if not _has_key(acc) or time.time() < (_cache().get("blocked") or {}).get(acc, 0):
        return None
    try:
        req = urllib.request.Request(api + path, headers={"Authorization": "Bearer " + kf.read_text().strip()})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8")) or {}
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            try:
                wait = max(float((exc.headers or {}).get("Retry-After")), 1.0)
            except (TypeError, ValueError):
                wait = SITE_TTL_S
            _cache_set("blocked", acc, time.time() + wait)
        return None
    except Exception:
        return None

def _post(api, path, acc, body):
    """POST with the account's own key: ``(status, answer)``, status None without an answer.  Never prints or logs a key."""
    import urllib.error, urllib.request
    try:
        req = urllib.request.Request(api + path, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Authorization": "Bearer " + (KEYDIR / f"{acc}.key").read_text().strip(), "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=PARKED_S) as r:
            return r.status, json.loads(r.read().decode("utf-8")) or {}
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail")
        except Exception:
            detail = None
        return exc.code, detail if isinstance(detail, dict) else {"message": str(detail or "")}
    except Exception as exc:
        return None, {"message": type(exc).__name__}

def _api(api):
    return (api or os.environ.get("MOTRES_API") or "https://aerostator.com").rstrip("/")

def site_takes(api=None, fresh=False):
    """The open takes of the site as ``[{holder, die, config, ...}]``, asked with the first key that gets an answer (the list is open to every account), at most
    once in SITE_TTL_S unless ``fresh``.  Without an answer: the last known list (None when there is none); with ``fresh`` always None, so that the
    recorded holds stay as they are."""
    api = _api(api)
    known = (_cache().get("takes") or {}).get(api)
    if _fresh(known) and not fresh:
        return known["takes"]
    for a in ACCOUNTS:
        d = _ask(api, "/api/takes", a)
        if d is not None:
            takes = list(d.get("takes") or [])
            _cache_set("takes", api, {"at": time.time(), "takes": takes, "parked": d.get("parked")})
            return takes
    return known["takes"] if known and not fresh else None


def site_parked(api=None):
    """The parked takes in the last answer of ``site_takes``; None = the site does not know parking (or never answered)."""
    return ((_cache().get("takes") or {}).get(_api(api)) or {}).get("parked")


def _forget_takes(api=None):
    """The next ``site_takes`` asks again."""
    def f(_st):
        known = (_cache().get("takes") or {}).get(_api(api))
        return dict(known, at=0) if known else None
    _cache_set("takes", _api(api), _locked(f))


def park_takes(acc, takes, session, reason, say, api=None):
    """Park ``takes`` with the key of ``acc``, their holder; ``leases.json`` remembers whose they are.  Returns the takes that stay."""
    api, left = _api(api), []
    for t in takes:
        code, d = _post(api, "/api/take/%s/park" % t.get("id"), acc, {"reason": reason})
        if code == 200:
            _remember_park(t.get("id"), session, acc)
            _log("park", acc, session, t.get("id"))
            say("agent-account: parked %s (%s); %s is free of it" % (t.get("id"), _take_name(t), acc))
        elif d.get("code") != "not_found":                      # not_found: saved or discarded in the meantime
            left.append(t)
            say("agent-account: %s (%s) stays on %s: %s" % (t.get("id"), _take_name(t), acc, d.get("message") or "HTTP %s" % code))
    if takes:
        _forget_takes(api)
        forget_workspace(acc, api)
    return left


def _remember_park(tid, session, acc):
    def f(st):
        parks = st.setdefault("parks", {})
        if session is None:
            parks.pop(tid, None)
        else:
            parks[tid] = {"session": session, "account": acc, "at": time.time()}
    _locked(f)


def session_parks(session, parked):
    """The parked takes of this session, the last parked first: ``[(id, account it was on), ...]``.  None is known for the nameless session."""
    if _norm(session) in ("", "unknown"):
        return []
    mine = {tid: p for tid, p in (_locked(lambda st: dict(st.get("parks") or {}))).items() if p.get("session") == session}
    for t in parked or []:
        if t.get("id") not in mine and _is_session_take(t, session):
            mine[t.get("id")] = {"account": str(t.get("holder") or "").split("@")[0], "at": 0}
    return [(tid, p.get("account")) for tid, p in sorted(mine.items(), key=lambda kv: -kv[1].get("at", 0))]


def resume_takes(acc, parks, session, say, api=None):
    """Resume the session's parked takes on ``acc``.  A refusal is said with the site's words and the command runs all the same: it may be the one that answers it."""
    for tid, _was in parks:
        code, d = _post(_api(api), "/api/take/%s/resume" % tid, acc, {})
        if code == 200:
            _remember_park(tid, None, acc)
            _log("resume", acc, session, tid)
            say("agent-account: resumed %s (%s) on %s" % (tid, _take_name(d.get("take") or {}), acc))
        elif d.get("code") == "not_found":                      # saved or discarded while it was parked
            _remember_park(tid, None, acc)
        else:
            say("agent-account: %s was NOT resumed (%s): %s" % (tid, d.get("code") or "HTTP %s" % code, d.get("message") or "no answer"))
    if parks:
        _forget_takes(api)
        forget_workspace(acc, api)


def workspace_leftovers(api=None, accounts=None, ask=True):
    """``{account: {"die", "config", "edited"}}`` for every account whose workspace holds unsaved edits (asked with that account's own key, at most once in
    SITE_TTL_S; ``ask=False``: only what is known already); an account that is clean or was never known is left out."""
    api = _api(api)
    out = {}
    for a in (accounts or ACCOUNTS):
        known = (_cache().get("workspace") or {}).get(f"{api} {a}")
        if ask and not _fresh(known):
            d = _ask(api, "/api/takes/workspace", a)
            if d is not None:
                c = d.get("context") or {}
                left = {"die": c.get("die"), "config": c.get("config"), "edited": list(d.get("edited") or [])} if d.get("unsaved") else None
                known = {"at": time.time(), "left": left}
                _cache_set("workspace", f"{api} {a}", known)
        if known and known.get("left"):
            out[a] = known["left"]
    return out


def forget_workspace(acc, api=None):
    """The account was leased for writing: what is known of its workspace is no longer true."""
    _cache_set("workspace", f"{_api(api)} {acc}", None)


def _leftover_text(info):
    keys = ", ".join(str(k) for k in (info.get("edited") or [])[:6])
    return "unsaved edits on %s / %s (%s)" % (info.get("die"), info.get("config"), keys or "?")


def _open_takes(takes, acc):
    return [t for t in (takes or []) if str(t.get("holder") or "").lower() == f"{acc}@{DOMAIN}"]


def _norm(x):
    return " ".join(str(x or "").split()).lower()


def _is_session_take(t, session):
    """A take is this session's when its own label or purpose IS the session name (the session writes it when it takes the motor): that holds even when the
    run that held the account died without recording it (SIGKILL)."""
    s = _norm(session)
    return bool(s) and s in (_norm(t.get("label")), _norm(t.get("purpose")))


def _take_name(t):
    return "%s / %s" % (t.get("die"), t.get("config"))


def _pick_read_only(order, takes, dirty):
    """The read-only choice among the free accounts: those a writing session cannot use come first (open takes, then a dirty workspace), a clean account
    without takes last; with the takes unknown, the last free account (agent1 stays for the writers)."""
    if takes is None:
        return order[-1:]
    taken = [a for a in order if _open_takes(takes, a)]
    rest = [a for a in order if a not in taken]
    return (taken + [a for a in rest if a in dirty] + [a for a in rest if a not in dirty])[:1]


def acquire(session, ttl_s, pid, takes=None, say=None, dirty=None, read_only=False, production=False, prefer=(), park=False, skip=()):
    """Lease a free account.  ``takes`` = the site's open takes (None = unknown: the first free account, as before).  Preference: an account that already holds
    takes of THIS session, then one with no open take; an account whose takes belong to another session is skipped (``say`` is told why).
    ``dirty`` = ``workspace_leftovers()`` (None = unknown): the account holding this session's takes always comes first (dirty or not: only the holder's account can read
    its takes); among the accounts without takes a clean workspace goes first, a dirty one is leased only when nothing else is free, and ``say`` names what it holds.
    ``park``: the site can park takes, so an account with takes of another session is leased too when no clean one is free (the caller parks them) - unless it is in
    ``skip`` or its takes are kept there (--keep-take) for some minutes more.  ``prefer``: accounts to choose first among the clean ones.
    ``read_only``: GET-only work, see ``_pick_read_only`` (takes of other sessions do not block it; a busy account still does).
    ``production``: production writes, chosen the same way (they use neither a take nor the workspace)."""
    say = say or (lambda msg: None)
    dirty = dirty or {}
    def f(st):
        holds = st.setdefault("holds", {})
        order, late = [], []
        for a in ACCOUNTS:
            if not _has_key(a):
                continue
            l = st.get(a)
            if l and _alive(l):
                late += [(a, l)] if _late(l) else []
                continue
            order.append(a)
        if read_only or production:
            pick = _pick_read_only(order, takes, dirty)
        elif takes is None:
            say("agent-account: the site's takes are not readable now: leasing the first free account")
            pick = order[:1]
        else:
            mine, clean, other = [], [], []
            for a in order:
                open_ = _open_takes(takes, a)
                h = holds.get(a) or {}
                if not open_:
                    clean.append(a)
                elif h.get("session") == session or all(_is_session_take(t, session) for t in open_):
                    mine.append(a)
                else:
                    other.append((a, open_, h.get("session")))
            can = [a for a, _o, _w in other if park and a not in skip and (holds.get(a) or {}).get("keep_until", 0) < time.time()]
            clean.sort(key=lambda a: a not in prefer)           # stable: the order of the accounts otherwise
            for a, open_, who in other:
                if a not in can:
                    say("agent-account: skipped %s: it holds %s (%s)" % (a, ", ".join(_take_name(t) for t in open_), ("a take of session %r" % who) if who else "a take of another session"))
            # the account that holds this session's takes comes first, dirty or not (a take is read and written by its holder's account only); then a clean one; a dirty one last
            # (one whose takes can be parked goes before it: parking leaves a clean workspace)
            pick = (mine + [x for x in clean if x not in dirty] + can + [x for x in clean if x in dirty])[:1]
        if not pick:
            for a, l in late:
                say("agent-account: %s is in use by session %r (pid %s) for %.1f h, longer than it asked for; if that run hangs: agent-account release %s"
                    % (a, l.get("session"), l.get("pid"), (time.time() - l.get("since", 0)) / 3600, a))
            return None
        a = pick[0]
        if a in dirty and not (read_only or production):
            say("agent-account: %s has %s left by an earlier session; no clean account is free. A take will answer 409 unsaved_work: save or discard it, "
                "or send replace: true if you mean to drop it." % (a, _leftover_text(dirty[a])))
        st[a] = {"session": session, "pid": pid, "started": _started(pid), "since": time.time(), "until": time.time() + ttl_s}
        if read_only:
            st[a]["read_only"] = True
        if production:
            st[a]["production"] = True
        return a
    return _locked(f)


def record_child(acc, pid, child):
    """The command the run ``pid`` started: it keeps the account busy when the run itself is killed."""
    def f(st):
        if (st.get(acc) or {}).get("pid") == pid:
            st[acc].update(child=child, child_started=_started(child))
    _locked(f)


def record_holds(acc, session, takes, keep_s=0):
    """After the command: the open takes the account holds belong to this session (or the record goes when it holds none), for ``keep_s`` seconds to it alone."""
    def f(st):
        holds = st.setdefault("holds", {})
        open_ = _open_takes(takes, acc) if takes is not None else None
        if open_ is None:
            return
        if open_:
            holds[acc] = {"session": session, "takes": [t.get("id") for t in open_], "at": time.time(), **({"keep_until": time.time() + keep_s} if keep_s else {})}
        else:
            holds.pop(acc, None)
    _locked(f)

def api_get(path, method="GET", env=None, opener=None, body=None):
    """``api_bytes`` with the answer as text, for a caller that expects JSON."""
    status, data = api_bytes(path, method, env, opener, body)
    return status, data.decode("utf-8", "replace")


def api_bytes(path, method="GET", env=None, opener=None, body=None):
    """One request to the site with the leased key (``MOTRES_API`` + ``MOTRES_AGENT_KEY``); returns ``(status, body as bytes)``.  Under a read-only lease
    (``MOTRES_AGENT_READONLY=1``) any method but GET / HEAD is refused before anything is sent.  Never prints or logs the key."""
    import urllib.request
    env = os.environ if env is None else env
    method = (method or "GET").upper()
    if env.get("MOTRES_AGENT_READONLY") == "1" and method not in ("GET", "HEAD"):
        raise PermissionError("agent-account: %s refused: this is a read-only lease (GET only)" % method)
    api, key = (env.get("MOTRES_API") or "").rstrip("/"), env.get("MOTRES_AGENT_KEY") or ""
    if not api or not key:
        raise SystemExit("agent-account api: no lease; run it as  agent-account run [--read-only] -- agent-account api PATH")
    req = urllib.request.Request(api + "/" + path.lstrip("/"), method=method, headers={"Authorization": "Bearer " + key},
                                 data=None if body is None else body.encode("utf-8"))
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with (opener or urllib.request.urlopen)(req, timeout=60) as r:
        return r.status, r.read()                               # in one read: a file cut off on the way is an error here, not a shorter file


def compare_files(order_files, paths, roles=()):
    """``(matched, problems)``: the files under ``paths`` against the files of an order (GET .../orders/{id}/files), by sha256; ``roles`` = only these kinds are expected.
    ``problems`` are lines for a person: another content under the same name, a missing file, a file the order does not have or does not want here."""
    want = [f for f in order_files if not roles or f["role"] in roles]
    aside = {f["sha256"]: f for f in order_files if f not in want}
    here = []
    for p in map(Path, paths):
        if not p.exists():
            raise FileNotFoundError(str(p))
        here += sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [p]
    here = [(p, hashlib.sha256(p.read_bytes()).hexdigest()) for p in here if not p.name.endswith("SHA256SUMS.txt")]
    found, problems = {sha for _p, sha in here}, []
    missing = {f["name"].casefold(): f for f in want if f["sha256"] not in found}
    missing.update({f["arcname"].rsplit("/", 1)[-1].casefold(): f for f in want if f["sha256"] not in found})
    named = set()
    for p, sha in here:
        if any(f["sha256"] == sha for f in want):
            continue
        other = missing.get(p.name.casefold())
        if other:
            named.add(other["arcname"])
            problems.append("DIFFERENT  %s: another content than %s of the order" % (p, other["arcname"]))
        elif sha in aside:
            problems.append("NOT ASKED  %s: in the order as %s, not one of %s" % (p, aside[sha]["role"], ", ".join(roles)))
        else:
            problems.append("EXTRA      %s: not a file of the order" % p)
    problems += ["MISSING    %s (%s)" % (f["arcname"], f["role"]) for f in want if f["sha256"] not in found and f["arcname"] not in named]
    return [f for f in want if f["sha256"] in found], problems


def files_check(die, config, order, paths, roles=(), get=api_bytes):
    """``agent-account files-check``; returns the exit code."""
    from urllib.parse import quote
    base = "/api/production/%s/%s/orders" % (quote(die, safe=""), quote(config, safe=""))
    if order.upper().startswith("PO-"):                         # the number a person knows; a route takes the id
        rows = json.loads(get(base)[1])["orders"]
        ids = [o["id"] for o in rows if str(o.get("number") or "").upper() == order.upper()]
        if len(ids) != 1:
            print("agent-account files-check: %s orders with the number %s in this production" % (len(ids) or "no", order), file=sys.stderr)
            return 1
        order = ids[0]
    answer = json.loads(get("%s/%s/files" % (base, quote(order, safe="")))[1])
    unknown = set(roles) - {f["role"] for f in answer["files"]}
    if unknown:
        print("agent-account files-check: the order has no file of the kind %s; it has %s" % (", ".join(sorted(unknown)), ", ".join(sorted({f["role"] for f in answer["files"]}))), file=sys.stderr)
        return 3
    try:
        matched, problems = compare_files(answer["files"], paths, roles)
    except OSError as exc:
        print("agent-account files-check: %s" % exc, file=sys.stderr)
        return 1
    for f in matched:
        print("OK         %s  %s" % (f["sha256"][:12], f["arcname"]))
    for line in problems:
        print(line)
    print("%s, %s: %s" % (answer.get("number") or order, answer.get("status"), "NOT the files of the order" if problems else "the same files (%d)" % len(matched)))
    return 3 if problems else 0


def give_answer(data, out=None):
    """The answer of ``agent-account api``, unchanged: into the file ``out``, or to stdout.  Returns the exit code."""
    if out:
        try:
            Path(out).write_bytes(data)
        except OSError as exc:
            print("agent-account api: the site answered, but the file was not written: %s" % exc, file=sys.stderr)
            return 1
        print("%s: %d bytes, sha256 %s" % (out, len(data), hashlib.sha256(data).hexdigest()), file=sys.stderr)
        return 0
    screen = sys.stdout.isatty()
    if screen and b"\0" in data:
        print("agent-account api: the answer is a file of %d bytes; write it with --out FILE" % len(data), file=sys.stderr)
        return 1
    sys.stdout.flush()
    sys.stdout.buffer.write(data + (b"\n" if screen else b""))
    sys.stdout.buffer.flush()
    return 0


#: what ``--production`` may WRITE: the segment after ``/api/production/{die}/{config}/``
PRODUCTION_WRITES = frozenset({"parts", "bom", "costs", "assembly-cost", "procurement", "order", "order-quantity", "orders", "shop-orders", "invoices"})
#: ... and the exact routes it may use besides those, ``*`` = one segment (an id): documents and the project's 3-D model.  Not a prefix on purpose: a neighbour
#: (documents/archive-replaced, PATCH documents/{id} that can show an internal file to the factory, model3d/{id}/download) stays closed
PRODUCTION_ROUTES = frozenset({
    ("POST", "/api/production/*/*/documents"), ("POST", "/api/production/*/*/documents/*/archive"),
    ("GET", "/api/projects/*/model3d"), ("GET", "/api/projects/*/model3d/*/model.glb"),
    ("POST", "/api/projects/*/model3d"), ("PATCH", "/api/projects/*/model3d/*"),
    ("GET", "/api/projects/*/documents"), ("POST", "/api/projects/*/documents"),        # the upload: see internal_upload_refusal
    ("GET", "/api/projects/*/schemas"), ("GET", "/api/projects/*/schemas/*"), ("GET", "/api/projects/*/schemas/*/versions/*"),
    ("PUT", "/api/projects/*/schemas/*")})                                              # a saved diagram: see internal_diagram_refusal and Gate.open_diagram
#: ... and may read besides ``/api/production``
PRODUCTION_READS = ("/api/production", "/api/orders", "/api/stock")
#: request headers the gate passes on; ``X-Take-Id`` is refused, the rest is dropped
GATE_HEADERS = ("Content-Type", "Accept", "Accept-Language", "User-Agent", "If-Match", "If-None-Match")
GATE_MAX_BODY = 100 * 1024 * 1024


def production_path(target):
    """The request target split and written again from its decoded segments, as ``(segments, path with query)``; None for a path that could mean another route to
    the server than it does here (an empty or dot segment, an encoded slash, a backslash, a control character)."""
    from urllib.parse import quote, unquote, urlsplit
    if not target.startswith("/") or target.startswith("//"):
        return None
    u = urlsplit(target)
    segs = [unquote(x) for x in u.path[1:].split("/")]
    if any(x in ("", ".", "..") or "/" in x or "\\" in x or any(ord(c) < 32 for c in x) for x in segs):
        return None
    return segs, "/" + "/".join(quote(x, safe="") for x in segs) + (("?" + u.query) if u.query else "")


def production_route(method, segs):
    """Whether the request is one of ``PRODUCTION_ROUTES``, segment by segment."""
    return any(m == method and len(want) == len(segs) and all(w in ("*", s) for w, s in zip(want, segs))
               for m, want in ((m, p[1:].split("/")) for m, p in PRODUCTION_ROUTES))


def is_project_upload(method, target):
    """Whether the request uploads a document of a project."""
    split = production_path(target)
    return method == "POST" and split is not None and split[0][:2] == ["api", "projects"] and split[0][3:] == ["documents"]


def internal_upload_refusal(ctype, body):
    """Why the upload of a project document is refused, or None when its form says ``internal=true`` once, plainly.  Stricter than the site's parser on purpose: what
    the two could read differently (a second field of the name, another spelling, an odd header, text outside the parts) is refused, not guessed."""
    m = re.fullmatch(r"""multipart/form-data;\s*boundary=("?)([A-Za-z0-9'+_.=-]{1,70})\1""", (ctype or "").strip(), re.I)
    if not m:
        return "an upload is multipart/form-data with a plain boundary"
    parts = (b"\r\n" + (body or b"")).split(b"\r\n--" + m[2].encode())
    if len(parts) < 3 or parts[0] or parts[-1] not in (b"--", b"--\r\n"):
        return "the form is not readable"
    form = {}
    for part in parts[1:-1]:
        head, sep, value = part.partition(b"\r\n\r\n")
        got = re.fullmatch(rb'''\r\nContent-Disposition: form-data; name="([^"\\\x00-\x1f]*)"(?:; filename="([^"\\\x00-\x1f]+)")?(?:\r\nContent-Type: [\x20-\x7e]+)?''', head, re.I)
        if not sep or not got:
            return "the form is not readable"
        name = got[1].decode("utf-8", "replace")
        if name == "price_restricted":
            return "a document with prices is not uploaded this way"
        if name not in ("file", "folder", "revision", "internal"):
            return "the form holds file, folder, revision and internal only, not %r" % name
        if name in form:
            return "%s is given twice" % name
        if (name == "file") != (got[2] is not None):
            return "%s is not sent as the site reads it" % name
        form[name] = value
    if form.get("internal", b"").lower() != b"true":
        return "a project document is uploaded with internal=true only"
    return None if "file" in form else "no file"


def is_diagram_save(method, target):
    """Whether the request saves a diagram of a project (tab Schemas)."""
    split = production_path(target)
    return method == "PUT" and split is not None and split[0][:2] == ["api", "projects"] and split[0][3:4] == ["schemas"]


def internal_diagram_refusal(body):
    """Why the save of a diagram is refused, or None when its body says ``"internal": true`` once.  Read as the site reads it (``json.loads`` of the bytes)."""
    def once(pairs):
        if len({k for k, _ in pairs}) != len(pairs):
            raise ValueError("a name is given twice")
        return dict(pairs)
    try:
        got = json.loads(body or b"", object_pairs_hook=once)
    except (ValueError, RecursionError):
        return "the body is not one plain JSON object"
    if not isinstance(got, dict):
        return "the body is not one plain JSON object"
    return None if got.get("internal") is True else 'a diagram is saved with "internal": true only'


def publish_target(text):
    """``DIE/CONFIG`` of ``--publish-revision`` as ``(die, config)``."""
    parts = tuple(text.split("/"))
    if len(parts) != 2 or any(x != x.strip() or x in ("", ".", "..") for x in parts):
        raise argparse.ArgumentTypeError("give one production as DIE/CONFIG")
    return parts


def is_publication(method, target):
    """Whether the request publishes a revision (not its preview)."""
    split = production_path(target)
    return method == "POST" and split is not None and split[0][:2] == ["api", "production"] and split[0][4:] == ["revisions"]


def revision_route(method, segs):
    """Whether a ``--publish-revision`` lease opens this route (of its own production; the caller compares the names)."""
    if segs[:2] != ["api", "production"]:
        return False
    if method == "POST":
        return segs[4:] in (["revisions"], ["revisions", "preview"])
    return method == "PUT" and len(segs) == 7 and segs[4] == "files" and segs[6] == "share"


def production_refusal(method, target, headers=None, publish=None):
    """Why a request is not one of a ``--production`` lease, or None when it is.  ``publish``: the ``(die, config)`` of ``--publish-revision``."""
    if any(str(k).lower() == "x-take-id" for k in (headers or {})):
        return "X-Take-Id: a production lease never works in a take"
    split = production_path(target)
    if split is None:
        return "a path that is not plain"
    segs = split[0]
    if production_route(method, segs):
        return None
    if publish and revision_route(method, segs):
        return None if tuple(segs[2:4]) == tuple(publish) else "this lease publishes a revision and shares files of %s only" % "/".join(publish)
    if method in ("GET", "HEAD"):
        return None if "/" + "/".join(segs[:2]) in PRODUCTION_READS else "it reads %s and a project's model3d, document list and diagrams only" % ", ".join(PRODUCTION_READS)
    if method not in ("POST", "PUT", "PATCH", "DELETE"):
        return "method %s" % method
    if segs[:2] != ["api", "production"] or len(segs) < 5 or segs[4] not in PRODUCTION_WRITES:
        return "it writes /api/production/{die}/{config}/<%s> and %s only" % (
            " | ".join(sorted(PRODUCTION_WRITES)), ", ".join(sorted("%s %s" % r for r in PRODUCTION_ROUTES if r[0] != "GET")))
    if segs[4] == "order" and segs[5:6] == ["suppliers"]:
        return "the supplier list of a production is not an order write"
    if segs[4] == "orders" and segs[6:7] in (["send"], ["place"]):
        return "it never mails or messages a supplier"
    return None


@contextlib.contextmanager
def production_gate(api, key, publish=None, note=None):
    """Serves the gate of a ``--production`` lease on 127.0.0.1; yields ``(its address, its token)``.  Never prints or logs the key.  ``publish``: the production one
    revision of which may be published; ``note(result)`` is called for every publication asked for."""
    import hmac, secrets, threading, urllib.error, urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    token = "gate_" + secrets.token_urlsafe(32)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):                    # the key goes to the address that was checked and nowhere else
            return None
    site = urllib.request.build_opener(NoRedirect)
    staff_of = set()                                            # the project document lists that answered is_staff
    once = threading.Lock()                                     # taken by a publication, given back only when the site refused it

    class Gate(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def answer(self, code, data, ctype="application/json", extra=()):
            self.send_response(code)
            for k, v in (("Content-Type", ctype), ("Content-Length", str(len(data))), *extra):
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def refuse(self, code, name, message):
            self.close_connection = True
            self.answer(code, json.dumps({"detail": {"code": name, "message": message}}).encode())

        def not_staff(self):
            """The site stores ``internal`` for MOTRES staff only and says nothing otherwise: ask it, once per project and lease."""
            path = production_path(self.path)[1].partition("?")[0]
            if path not in staff_of:
                try:
                    with site.open(urllib.request.Request(api + path, headers={"Authorization": "Bearer " + key}), timeout=60) as r:
                        if json.loads(r.read().decode("utf-8")).get("is_staff") is not True:
                            return "the site would not keep the document internal for this account"
                except Exception as exc:                        # noqa: BLE001 - say what failed, never the key
                    return "the site did not say whether it keeps the document internal (%s)" % (getattr(exc, "code", None) or type(exc).__name__)
                staff_of.add(path)
            return None

        def open_diagram(self):
            """Such a save must not change what a customer reads: a diagram that is open to everybody is renewed under an ordinary lease.  Asked before every save."""
            segs, path = production_path(self.path)
            try:
                url = api + path.partition("?")[0].rpartition("/")[0]
                with site.open(urllib.request.Request(url, headers={"Authorization": "Bearer " + key}), timeout=60) as r:
                    got = json.loads(r.read().decode("utf-8"))
                if got.get("staff") is not True:
                    return "the site would not keep the diagram internal for this account"
                if any(row["id"] == segs[4] and not row.get("internal") and row.get("automatic") is not True for row in got["schemas"]):
                    return "the diagram %s is open to everybody; save yours under another name, or take an ordinary lease" % segs[4]
            except Exception as exc:                            # noqa: BLE001 - say what failed, never the key
                return "the site did not say who reads this diagram (%s)" % (getattr(exc, "code", None) or type(exc).__name__)
            return None

        def handle_one(self):
            if not hmac.compare_digest((self.headers.get("Authorization") or "").encode(), ("Bearer " + token).encode()):
                return self.refuse(401, "production_lease", "agent-account: not the token of this lease")
            why = production_refusal(self.command, self.path, self.headers, publish)
            if why:
                return self.refuse(403, "production_lease", "agent-account: %s refused under a --production lease: %s" % (self.command, why))
            size = self.headers.get("Content-Length") or "0"
            if self.headers.get("Transfer-Encoding") or not size.isdigit():
                return self.refuse(411, "length_required", "agent-account: send Content-Length")
            if int(size) > GATE_MAX_BODY:
                return self.refuse(413, "too_large", "agent-account: the body is too large")
            body = self.rfile.read(int(size)) if int(size) else None
            if is_project_upload(self.command, self.path):
                why = internal_upload_refusal(self.headers.get("Content-Type"), body) or self.not_staff()
                if why:
                    return self.refuse(403, "production_lease", "agent-account: POST refused under a --production lease: %s" % why)
            if is_diagram_save(self.command, self.path):
                why = internal_diagram_refusal(body) or self.open_diagram()
                if why:
                    return self.refuse(403, "production_lease", "agent-account: PUT refused under a --production lease: %s" % why)
            publication = is_publication(self.command, self.path)
            if publication and not once.acquire(blocking=False):
                return self.refuse(403, "production_lease", "agent-account: one publication per lease, and this lease has used it")
            head = {k: self.headers[k] for k in GATE_HEADERS if self.headers.get(k)}
            req = urllib.request.Request(api + production_path(self.path)[1], data=body, method=self.command, headers={**head, "Authorization": "Bearer " + key})
            try:
                try:
                    r = site.open(req, timeout=600)
                except urllib.error.HTTPError as exc:
                    r = exc                                     # the site's own refusal goes back as it is
                with r:
                    code, data, got = r.status, r.read(), r.headers
            except Exception as exc:                            # noqa: BLE001 - say what failed, never the key
                if publication and note:
                    note("no answer")
                return self.refuse(502, "site_unreachable", "agent-account: the site did not answer (%s); a write may have been stored, read it back" % type(exc).__name__)
            if publication:
                if 300 <= code < 500:
                    once.release()
                if note:
                    note(code)
            self.answer(code, data, got.get("Content-Type") or "application/octet-stream",
                        [(k, got[k]) for k in ("Content-Disposition", "ETag", "Location", "Retry-After") if got.get(k)])

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = handle_one

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Gate)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1], token
    finally:
        srv.shutdown()
        srv.server_close()


def release(acc, pid=None):
    def f(st):
        l = st.get(acc)
        if l and (pid is None or l.get("pid") == pid):
            st.pop(acc, None)
    _locked(f)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--session", default=os.environ.get("AGENT_SESSION", "unknown"))
    r.add_argument("--ttl-min", type=float, default=180); r.add_argument("--wait-min", type=float, default=10)
    r.add_argument("--keep-take", type=float, nargs="?", const=30, default=0, metavar="MIN", help="leave the takes on the account after the command, for MIN minutes (30), because the "
                                                                                                  "next command must find the workspace as it is; without it they are parked")
    mode = r.add_mutually_exclusive_group()
    mode.add_argument("--production", action="store_true", help="writes to a production's parts, BOM, orders, prices and documents, a project's 3-D model and its internal documents only (enforced): may use an account "
                                                                "holding other sessions' takes; never records holds")
    mode.add_argument("--read-only", action="store_true", help="GET-only work: may use an account holding other sessions' takes; never records holds")
    r.add_argument("--publish-revision", type=publish_target, metavar="DIE/CONFIG", help="with --production: also preview and publish ONE revision of this production and share its files "
                                                                                      "(it tells the supplier: only after the owner's yes)")
    r.add_argument("argv", nargs=argparse.REMAINDER)
    sub.add_parser("status")
    ap_ = sub.add_parser("api"); ap_.add_argument("path"); ap_.add_argument("--method", default="GET")
    ap_.add_argument("--json", default=None, help="a JSON body: the text, or @FILE")
    ap_.add_argument("--out", default=None, metavar="FILE", help="write the answer to this file, byte for byte; nothing is written when the site refuses")
    fc = sub.add_parser("files-check"); fc.add_argument("die"); fc.add_argument("config"); fc.add_argument("order"); fc.add_argument("paths", nargs="+", metavar="PATH")
    fc.add_argument("--roles", default="", help="only these kinds of files are expected, by comma: gerber, drill, bom, cpl, 3d, schematic, notes, pdf, step, dxf")
    rl = sub.add_parser("release"); rl.add_argument("name", choices=ACCOUNTS); rl.add_argument("--session", default=os.environ.get("AGENT_SESSION"))
    a = ap.parse_args()
    if a.cmd == "status":
        st = _locked(lambda s: dict(s))
        left = workspace_leftovers()
        for acc in ACCOUNTS:
            key = ("key ok" if _has_key(acc) else "NO KEY (owner has not placed it, or the file is empty)")
            l = st.get(acc)
            h = (st.get("holds") or {}).get(acc)
            if acc in left:
                key += "; " + _leftover_text(left[acc])
            if h and not l:
                kept = time.strftime(", kept until %H:%M", time.localtime(h["keep_until"])) if h.get("keep_until", 0) > time.time() else ""
                busy = "free (holds takes of session %r%s)" % (h.get("session"), kept)
                print(f"{acc}: {busy}; {key}")
                continue
            if l:
                since = time.strftime("%H:%M", time.localtime(l["since"]))
                busy = "BUSY %s pid %s since %s%s%s" % (l["session"], l["pid"], since, " read-only" if l.get("read_only") else " production" if l.get("production") else "",
                                                        " (stale)" if not _alive(l) else " (over its time)" if _late(l) else "")
            else:
                busy = "free"
            print(f"{acc}: {busy}; {key}")
        return 0
    if a.cmd == "api":
        if a.out is not None and (not a.out or Path(a.out).is_dir() or not Path(a.out).absolute().parent.is_dir()):
            print("agent-account api: --out %s: not a file name in an existing folder; nothing was sent" % (a.out or "''"), file=sys.stderr); return 2
        try:
            code, body = api_bytes(a.path, a.method, body=Path(a.json[1:]).read_text("utf-8") if (a.json or "").startswith("@") else a.json)
            return give_answer(body, a.out) or (0 if code < 400 else 1)
        except PermissionError as exc:
            print(exc, file=sys.stderr); return 77
        except Exception as exc:                                # noqa: BLE001 - say what failed, never the key
            print("agent-account api: %s %s" % (type(exc).__name__, getattr(exc, "code", "")), file=sys.stderr)
            if hasattr(exc, "code") and hasattr(exc, "read"):   # the site's (or the gate's) own words
                print(exc.read(2000).decode("utf-8", "replace"), file=sys.stderr)
            return 1
    if a.cmd == "files-check":
        try:
            return files_check(a.die, a.config, a.order, a.paths, [r.strip() for r in a.roles.split(",") if r.strip()])
        except Exception as exc:                                # noqa: BLE001 - as above
            print("agent-account files-check: %s %s" % (type(exc).__name__, getattr(exc, "code", "")), file=sys.stderr)
            if hasattr(exc, "code") and hasattr(exc, "read"):
                print(exc.read(2000).decode("utf-8", "replace"), file=sys.stderr)
            return 1
    if a.cmd == "release":
        l = _locked(lambda s: s.get(a.name))
        if not l:
            print(f"{a.name} is not leased"); return 0
        if _alive(l):
            if l.get("session") != a.session and not _late(l):
                print("agent-account: %s is in use by session %r until %s at least; not released (your own session: --session NAME)"
                      % (a.name, l.get("session"), time.strftime("%H:%M", time.localtime(l.get("until", 0)))), file=sys.stderr)
                return 1
            if _alive({"pid": l.get("pid"), "started": l.get("started")}):
                _kill(int(l["pid"]), signal.SIGTERM)            # the run ends its command and records the takes
            else:
                _end_command(int(l["child"]), signal.SIGTERM)
            end = time.monotonic() + STOP_S + 65                # the run asks the site for the takes before it goes
            while _alive(l) and time.monotonic() < end:
                time.sleep(0.2)
            if _alive(l):
                print("agent-account: the run (pid %s) does not end; %s stays in use" % (l.get("pid"), a.name), file=sys.stderr)
                return 1
        release(a.name, l.get("pid")); _log("release-manual", a.name, a.session); return 0
    if a.publish_revision and not a.production:
        ap.error("--publish-revision works only with --production")
    argv = a.argv[1:] if a.argv[:1] == ["--"] else a.argv
    if not argv:
        print("agent-account run: give a command after --", file=sys.stderr); return 2
    deadline = time.time() + a.wait_min * 60
    pid = os.getpid()
    acc, stuck, parks, writes = None, {}, [], not (a.read_only or a.production)
    say = lambda m: print(m, file=sys.stderr, flush=True)       # noqa: E731
    while acc is None:
        takes = site_takes()
        parked = site_parked()
        parks = session_parks(a.session, parked) if writes else []
        acc = acquire(a.session, a.ttl_min * 60, pid, takes=takes, say=say, dirty=workspace_leftovers(ask=writes), read_only=a.read_only, production=a.production,
                      prefer=[was for _t, was in parks], park=parked is not None, skip=[x for x, at in stuck.items() if time.time() - at < SITE_TTL_S])
        if acc and writes and parked is not None:               # takes of another session left on it: parked before this command gets the account
            theirs = _locked(lambda st: (st.get("holds") or {}).get(acc) or {}).get("session")
            alien = [t for t in _open_takes(takes, acc) if theirs != a.session and not _is_session_take(t, a.session)]
            if alien and park_takes(acc, alien, theirs or alien[0].get("label") or "unknown", "the account is needed by session %s" % a.session, say):
                stuck[acc] = time.time()
                release(acc, pid)
                acc = None
                continue
        if acc is None:
            if time.time() > deadline:
                print("agent-account: all site accounts busy (or no keys placed) -> use a batch job", file=sys.stderr)
                return 75
            time.sleep(20)
    _log("lease-read-only" if a.read_only else "lease-production" if a.production else "lease", acc, a.session, pid)
    if a.publish_revision:
        _log("lease-publish-revision", acc, a.session, "/".join(a.publish_revision))
    gate = contextlib.nullcontext()
    before = dict.fromkeys((signal.SIGTERM, signal.SIGHUP, signal.SIGINT))      # signal: its handler before this run
    try:
        env = dict(os.environ, MOTRES_API=os.environ.get("MOTRES_API", "https://aerostator.com"),
                   MOTRES_AGENT_ACCOUNT=f"{acc}@motresres.com",
                   MOTRES_AGENT_KEY=(KEYDIR / f"{acc}.key").read_text().strip())
        if a.read_only:
            env["MOTRES_AGENT_READONLY"] = "1"
        else:
            env.pop("MOTRES_AGENT_READONLY", None)
        if a.production:                                        # the command gets the gate's address and token, never the site key
            gate = production_gate(env["MOTRES_API"].rstrip("/"), env.pop("MOTRES_AGENT_KEY"), a.publish_revision,
                                   lambda result: _log("publish-revision", acc, a.session, "/".join(a.publish_revision), result))
        child = None

        def _end(signum, _frame):
            # SIGTERM / SIGHUP / Ctrl-C: end the command, then leave through the ``finally`` below so the open takes are recorded (SIGKILL cannot be caught:
            # that case is covered by the take's own label / purpose, see _is_session_take, and by the lease's "child")
            for s in before:
                signal.signal(s, signal.SIG_IGN)
            if child is not None:
                _end_command(child.pid, signum)
            raise SystemExit(128 + signum)
        for s in list(before):
            if signal.getsignal(s) == signal.SIG_IGN:           # nohup, or "&" in a script: stays as the caller wants it
                del before[s]
            else:
                before[s] = signal.signal(s, _end)
        print(f"agent-account: running as {acc}@motresres.com{' (read-only)' if a.read_only else ' (production writes only)' if a.production else ''}", file=sys.stderr, flush=True)
        if a.publish_revision:
            print("agent-account: may publish ONE revision of %s" % "/".join(a.publish_revision), file=sys.stderr, flush=True)
        if parks:
            resume_takes(acc, parks, a.session, say)
        with gate as at:
            if at:
                env["MOTRES_API"], env["MOTRES_AGENT_KEY"] = at
            child = subprocess.Popen(argv, env=env)
            record_child(acc, pid, child.pid)
            return child.wait()
    finally:
        for s in before:                                        # a second signal must not skip the release
            signal.signal(s, signal.SIG_IGN)
        if not (a.read_only or a.production):                   # a read-only or production lease never touches "holds"
            forget_workspace(acc)
            left = site_takes(fresh=True)
            if left is not None and not a.keep_take and site_parked() is not None:
                left = park_takes(acc, _open_takes(left, acc), a.session, "the command of its session ended", say)
            record_holds(acc, a.session, left, a.keep_take * 60)
        release(acc, pid); _log("release", acc, a.session, pid)
        for s, h in before.items():
            signal.signal(s, h or signal.SIG_DFL)

if __name__ == "__main__":
    sys.exit(main())
