"""Is the US copy of the open library young enough?  (docs/regions/INSTALL_US_MIRROR.md section 2b)

    python -m motor_ai_sim.regions.mirror_age [--max-min 60] [--mail]

The mirror job runs every 15 minutes and may refuse for ever (a file edited by hand on US), wait for ever (EU does not answer: the
unit calls that a success) or not run at all.  Nobody heard of it: in December 2026 the copy stood still for 19 days.

Two servers look at the same copy, each at something the other one cannot fake by standing still:

* US: the state the job writes after every pass that went through: the time of the last comparison of the files, and the time of the
  last merge of the saved results (that part can stand still alone, while the files go on);
* EU: the list of files EU writes whenever US asks for the manifest.  Old = US has not asked: its timer or the server is down.

Exit 0 = young enough (or one server only), 1 = too old, with one sentence per reason.  ``--mail``: one mail to the owner when it becomes
too old, one a day while it lasts, one when it is over (``owner_report.send``: his address only).
"""
from __future__ import annotations

import argparse
import html
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

from motor_ai_sim.regions import catalog_mirror as MI
from motor_ai_sim.regions import config as RC

MAX_AGE_MIN = 60.0
REPEAT_S = 86400.0


def _span(s: float) -> str:
    m = int(max(0.0, s) // 60)
    return "%d min" % m if m < 120 else "%d h" % (m // 60) if m < 2880 else "%d days" % (m // 1440)


def _old(ts: Any, now: float, max_s: float) -> Optional[str]:
    """How old, when it is too old (or no time at all); None when it is young enough."""
    try:
        age = now - float(ts)
    except (TypeError, ValueError):
        return "never"
    return "%s ago" % _span(age) if age > max_s else None


def _why_us() -> str:
    try:
        ref = json.loads((MI.work_dir() / "plan.json").read_text(encoding="utf-8")).get("refuse")
    except (OSError, ValueError, AttributeError):
        return ""
    if not isinstance(ref, dict):
        return ""
    return " The last pass was refused: %s." % str(ref.get("why") or "exit %s" % ref.get("code"))[:300].rstrip(".")


def reasons(now: float, max_s: float = MAX_AGE_MIN * 60) -> List[str]:
    """Why the copy is too old, seen from this server; ``[]`` = young enough."""
    if RC.local_region() == "eu":
        from motor_ai_sim.regions import catalog_manifest as CM
        try:
            asked: Any = CM.rsync_filter_path().stat().st_mtime
        except OSError:
            asked = None
        old = _old(asked, now, max_s)
        return ["The US server last asked for the list of files: %s." % old] if old else []
    st = MI.load_state()
    if not st.get("initialised"):
        return ["There is no record of any pass: the first run was not done, or the state file cannot be read."]
    out = []
    old = _old(st.get("ts"), now, max_s)
    if old:
        out.append("The files were last compared with EU: %s.%s" % (old, _why_us()))
    old = _old((st.get("extracts") or {}).get("ts"), now, max_s)
    if old:
        out.append("The saved results were last taken over from EU: %s." % old)
    return out


# ── the mail ─────────────────────────────────────────────────────────────────

def _memory() -> Path:
    return MI.work_dir() / "age_alarm.json"


def _notice(subject: str, lines: List[str]) -> Any:
    return SimpleNamespace(subject=subject, text="\n".join([subject, "", *lines, ""]),
                           html="<!doctype html><html lang=\"en\"><body style=\"font-family:sans-serif;font-size:15px\"><h1 style=\"font-size:18px\">%s</h1>%s"
                                "</body></html>" % (html.escape(subject), "".join("<p>%s</p>" % html.escape(x) for x in lines)))


def tell(why: List[str], now: float, *, send: Optional[Callable[[Any], Dict[str, Any]]] = None) -> str:
    """Mail the owner when that is due; what was done, in one word.  A mail that failed is due again at the next pass."""
    from motor_ai_sim.json_store import load_dict, save_dict
    if send is None:
        from motor_ai_sim.owner_report.send import send_notice as send
    mem = dict(load_dict(_memory()))
    server = RC.local_region().upper()
    if why:
        if now - float(mem.get("mailed_at") or 0.0) < REPEAT_S:
            return "told already"
        note = _notice("The US copy of the motor library is out of date", why + [
            "Seen from the %s server.  The accounts of the US server see old motors and old results until it is repaired." % server,
            "Look on the US server: journalctl -u motres-catalog-mirror.service -n 50 (what the exit codes mean: docs/regions/INSTALL_US_MIRROR.md)."])
        new = {"since": mem.get("since") or now, "mailed_at": now}
    elif mem.get("mailed_at"):
        note = _notice("The US copy of the motor library is up to date again",
                       ["Seen from the %s server.  It was out of date for %s." % (server, _span(now - float(mem.get("since") or now)))])
        new = {}
    else:
        return "nothing to tell"
    if not send(note).get("sent"):
        return "mail failed"
    save_dict(_memory(), new)
    return "mailed"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="mirror_age", description="Alarm when the US copy of the open library is too old.")
    ap.add_argument("--max-min", type=float, default=MAX_AGE_MIN)
    ap.add_argument("--mail", action="store_true", help="mail the owner when it becomes too old, daily while it lasts, and when it is over")
    a = ap.parse_args(argv)
    if not RC.peer_configured():
        print("mirror age: one server only, there is no copy to look at")
        return 0
    now = time.time()
    why = reasons(now, a.max_min * 60)
    for line in why:
        print("mirror age: " + line, file=sys.stderr)
    if not why:
        print("mirror age: ok, younger than %g min" % a.max_min)
    if a.mail:
        print("mirror age: " + tell(why, now))
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main())
