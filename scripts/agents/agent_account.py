#!/usr/bin/env python3
"""agent-account: lease one of the shared site accounts agent1..agent4 for a computation (owner 2026-11-29).

  agent-account run [--session NAME] [--ttl-min N] [--wait-min N] [--read-only] -- <command ...>
      leases a free account, runs <command> with MOTRES_API=https://aerostator.com and MOTRES_AGENT_KEY=<key>
      in ITS environment only, releases the account when the command ends (also on error / Ctrl-C).
  agent-account api PATH      (inside a lease) GET PATH with the leased key and print the answer; --method X for another
                              method, refused under a read-only lease
  agent-account status        who holds which account, since when
  agent-account release NAME  free a stuck lease (only your own session, or one past its TTL)

Keys: ~/.config/motres/agent_keys/agentN.key (one line, put there by the OWNER; never print, copy or log them).
If every account is busy longer than --wait-min (default 10), exit 75: use a batch job (motres-agent-job) instead.

TAKES (owner 2026-12-05, bug reported by US . ferrite): an account may hold only a few motors at the site (take_limit), and a take outlives the lease that
made it.  So a free account whose open takes belong to ANOTHER session is NOT leased (the new session would be stuck with 409 take_limit): the tool asks the site
(GET /api/takes) and skips it, preferring an account that already holds takes of THIS session, then an account with none.  After the command it records which
open takes the account holds for the session (leases.json "holds").  It says which account it gave and which it skipped, and why.  Without an answer
from the site the old rule (first free account) applies, with a warning.

UNSAVED WORK (owner 2026-12-06, coordinator): an account's shared workspace can still hold unsaved edits of a finished session; the next POST /api/take then
meets 409 unsaved_work.  So the tool asks the site (GET /api/takes/workspace, with that account's own key) and prefers an account with a CLEAN workspace.  When
only dirty ones are free it leases one anyway and says which machine and which keys are left over (``status`` shows them too); it never discards anything.
Without an answer for an account (older site, no network) that account counts as clean.

READ-ONLY (2026-12-21, coordinator; a thread watcher waited 4 h because every account held parked takes of other sessions): ``run --read-only`` is for
GET-only work.  Take ownership and take_limit do not matter for reads, so it may lease a free account whose open takes belong to another session (it PREFERS
those, and dirty workspaces, so the accounts a writing session can use stay free); it never leases a BUSY account (a live lease of any kind).  The child gets
MOTRES_AGENT_READONLY=1; ``agent-account api`` refuses a non-GET under it (a command that calls the site by itself is on its honour).  A read-only lease
never records or changes "holds" and never makes a take.
"""
import argparse, fcntl, json, os, subprocess, sys, time
from pathlib import Path

ACCOUNTS = ["agent1", "agent2", "agent3", "agent4"]
DOMAIN = "motresres.com"
KEYDIR = Path.home() / ".config/motres/agent_keys"
STATE = Path.home() / "jobs/agent_accounts/leases.json"
LOCK = STATE.with_suffix(".lock")
LOG = STATE.parent / "lease_log.tsv"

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

def _alive(lease):
    if time.time() > lease.get("until", 0):
        return False
    try:
        os.kill(int(lease.get("pid", 0)), 0); return True
    except Exception:
        return False

def _log(*f):
    with open(LOG, "a") as fh:
        fh.write("\t".join([time.strftime("%Y-%m-%dT%H:%M:%S")] + [str(x) for x in f]) + "\n")

def site_takes(api=None):
    """The open takes of the site as ``[{holder, die, config, ...}]``, asked with the first key found (the list is open to every account), or None when the
    site does not answer.  Never prints or logs a key."""
    import urllib.request
    api = (api or os.environ.get("MOTRES_API") or "https://aerostator.com").rstrip("/")
    for a in ACCOUNTS:
        kf = KEYDIR / f"{a}.key"
        if not kf.exists():
            continue
        try:
            req = urllib.request.Request(api + "/api/takes", headers={"Authorization": "Bearer " + kf.read_text().strip()})
            with urllib.request.urlopen(req, timeout=15) as r:
                return list((json.loads(r.read().decode("utf-8")) or {}).get("takes") or [])
        except Exception:
            continue
    return None


def workspace_leftovers(api=None, accounts=None):
    """``{account: {"die", "config", "edited"}}`` for every account whose workspace holds unsaved edits (asked with that account's own key); an account that is
    clean or does not answer is left out.  Never prints or logs a key."""
    import urllib.request
    api = (api or os.environ.get("MOTRES_API") or "https://aerostator.com").rstrip("/")
    out = {}
    for a in (accounts or ACCOUNTS):
        kf = KEYDIR / f"{a}.key"
        if not kf.exists():
            continue
        try:
            req = urllib.request.Request(api + "/api/takes/workspace", headers={"Authorization": "Bearer " + kf.read_text().strip()})
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read().decode("utf-8")) or {}
        except Exception:
            continue
        if d.get("unsaved"):
            c = d.get("context") or {}
            out[a] = {"die": c.get("die"), "config": c.get("config"), "edited": list(d.get("edited") or [])}
    return out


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


def acquire(session, ttl_s, pid, takes=None, say=None, dirty=None, read_only=False):
    """Lease a free account.  ``takes`` = the site's open takes (None = unknown: the first free account, as before).  Preference: an account that already holds
    takes of THIS session, then one with no open take; an account whose takes belong to another session is skipped (``say`` is told why).
    ``dirty`` = ``workspace_leftovers()`` (None = unknown): the account holding this session's takes always comes first (dirty or not: only the holder's account can read
    its takes); among the accounts without takes a clean workspace goes first, a dirty one is leased only when nothing else is free, and ``say`` names what it holds.
    ``read_only``: GET-only work, see ``_pick_read_only`` (takes of other sessions do not block it; a busy account still does)."""
    say = say or (lambda msg: None)
    dirty = dirty or {}
    def f(st):
        holds = st.setdefault("holds", {})
        order = []
        for a in ACCOUNTS:
            if not (KEYDIR / f"{a}.key").exists():
                continue
            l = st.get(a)
            if l and _alive(l):
                continue
            order.append(a)
        if read_only:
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
            for a, open_, who in other:
                say("agent-account: skipped %s: it holds %s (%s)" % (a, ", ".join(_take_name(t) for t in open_), ("a take of session %r" % who) if who else "a take of another session"))
            # the account that holds this session's takes comes first, dirty or not (a take is read and written by its holder's account only); then a clean one; a dirty one last
            pick = (mine + [x for x in clean if x not in dirty] + [x for x in clean if x in dirty])[:1]
        if not pick:
            return None
        a = pick[0]
        if a in dirty and not read_only:
            say("agent-account: %s has %s left by an earlier session; no clean account is free. A take will answer 409 unsaved_work: save or discard it, "
                "or send replace: true if you mean to drop it." % (a, _leftover_text(dirty[a])))
        st[a] = {"session": session, "pid": pid, "since": time.time(), "until": time.time() + ttl_s}
        if read_only:
            st[a]["read_only"] = True
        return a
    return _locked(f)


def record_holds(acc, session, takes):
    """After the command: the open takes the account holds belong to this session (or the record goes when it holds none)."""
    def f(st):
        holds = st.setdefault("holds", {})
        open_ = _open_takes(takes, acc) if takes is not None else None
        if open_ is None:
            return
        if open_:
            holds[acc] = {"session": session, "takes": [t.get("id") for t in open_], "at": time.time()}
        else:
            holds.pop(acc, None)
    _locked(f)

def api_get(path, method="GET", env=None, opener=None):
    """One request to the site with the leased key (``MOTRES_API`` + ``MOTRES_AGENT_KEY``); returns ``(status, body)``.  Under a read-only lease
    (``MOTRES_AGENT_READONLY=1``) any method but GET / HEAD is refused before anything is sent.  Never prints or logs the key."""
    import urllib.request
    env = os.environ if env is None else env
    method = (method or "GET").upper()
    if env.get("MOTRES_AGENT_READONLY") == "1" and method not in ("GET", "HEAD"):
        raise PermissionError("agent-account: %s refused: this is a read-only lease (GET only)" % method)
    api, key = (env.get("MOTRES_API") or "").rstrip("/"), env.get("MOTRES_AGENT_KEY") or ""
    if not api or not key:
        raise SystemExit("agent-account api: no lease; run it as  agent-account run [--read-only] -- agent-account api PATH")
    req = urllib.request.Request(api + "/" + path.lstrip("/"), method=method, headers={"Authorization": "Bearer " + key})
    with (opener or urllib.request.urlopen)(req, timeout=60) as r:
        return r.status, r.read().decode("utf-8", "replace")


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
    r.add_argument("--read-only", action="store_true", help="GET-only work: may use an account holding other sessions' takes; never records holds")
    r.add_argument("argv", nargs=argparse.REMAINDER)
    sub.add_parser("status")
    ap_ = sub.add_parser("api"); ap_.add_argument("path"); ap_.add_argument("--method", default="GET")
    rl = sub.add_parser("release"); rl.add_argument("name")
    a = ap.parse_args()
    if a.cmd == "status":
        st = _locked(lambda s: dict(s))
        left = workspace_leftovers()
        for acc in ACCOUNTS:
            kf = KEYDIR / f"{acc}.key"
            key = ("key ok" if kf.exists() and kf.read_text().strip().startswith("emk_") else "NO KEY (owner has not placed it, or the file is empty)")
            l = st.get(acc)
            h = (st.get("holds") or {}).get(acc)
            if acc in left:
                key += "; " + _leftover_text(left[acc])
            if h and not l:
                busy = "free (holds takes of session %r)" % h.get("session")
                print(f"{acc}: {busy}; {key}")
                continue
            if l:
                since = time.strftime("%H:%M", time.localtime(l["since"]))
                busy = "BUSY %s pid %s since %s%s%s" % (l["session"], l["pid"], since, " read-only" if l.get("read_only") else "", "" if _alive(l) else " (stale)")
            else:
                busy = "free"
            print(f"{acc}: {busy}; {key}")
        return 0
    if a.cmd == "api":
        try:
            code, body = api_get(a.path, a.method)
        except PermissionError as exc:
            print(exc, file=sys.stderr); return 77
        except Exception as exc:                                # noqa: BLE001 - say what failed, never the key
            print("agent-account api: %s %s" % (type(exc).__name__, getattr(exc, "code", "")), file=sys.stderr); return 1
        print(body); return 0 if code < 400 else 1
    if a.cmd == "release":
        release(a.name); _log("release-manual", a.name); return 0
    argv = a.argv[1:] if a.argv[:1] == ["--"] else a.argv
    if not argv:
        print("agent-account run: give a command after --", file=sys.stderr); return 2
    deadline = time.time() + a.wait_min * 60
    pid = os.getpid()
    acc = None
    while acc is None:
        acc = acquire(a.session, a.ttl_min * 60, pid, takes=site_takes(), say=lambda m: print(m, file=sys.stderr), dirty=workspace_leftovers(),
                      read_only=a.read_only)
        if acc is None:
            if time.time() > deadline:
                print("agent-account: all site accounts busy (or no keys placed) -> use a batch job", file=sys.stderr)
                return 75
            time.sleep(20)
    _log("lease-read-only" if a.read_only else "lease", acc, a.session, pid)
    try:
        env = dict(os.environ, MOTRES_API=os.environ.get("MOTRES_API", "https://aerostator.com"),
                   MOTRES_AGENT_ACCOUNT=f"{acc}@motresres.com",
                   MOTRES_AGENT_KEY=(KEYDIR / f"{acc}.key").read_text().strip())
        if a.read_only:
            env["MOTRES_AGENT_READONLY"] = "1"
        else:
            env.pop("MOTRES_AGENT_READONLY", None)
        child = None

        def _end(signum, _frame):
            # SIGTERM / SIGHUP: pass it on, then leave through the ``finally`` below so the open takes are recorded (SIGKILL cannot be caught:
            # that case is covered by the take's own label / purpose, see _is_session_take)
            try:
                if child is not None:
                    child.send_signal(signum)
            except Exception:
                pass
            raise SystemExit(128 + signum)
        import signal as _sg
        for _s in (_sg.SIGTERM, _sg.SIGHUP):
            _sg.signal(_s, _end)
        print(f"agent-account: running as {acc}@motresres.com{' (read-only)' if a.read_only else ''}", file=sys.stderr, flush=True)
        child = subprocess.Popen(argv, env=env)
        return child.wait()
    finally:
        if not a.read_only:                                     # a read-only lease never touches "holds"
            record_holds(acc, a.session, site_takes())
        release(acc, pid); _log("release", acc, a.session, pid)

if __name__ == "__main__":
    sys.exit(main())
