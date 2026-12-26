"""New notices about the software our servers run (library upkeep).

    bash deploy/library_notes.sh | python -m motor_ai_sim.library_notes [--mail]

Once a night the host writes down what really runs (deploy/library_notes.sh: names and versions, nothing else), one line per package:
``place <TAB> ecosystem <TAB> name <TAB> version [<TAB> build]``, ``build`` = only the build of the pages uses it.  The public list of osv.dev
says which notices name these versions, the list of CISA which of them are used in attacks.

The owner gets a mail (``owner_report.send``: his address only) when something is NEW: a notice graded critical or high, or not graded, about
software that runs, or one that is used in attacks whatever it is about.  The first run takes stock.  When nobody could ask for three days, he
is told that too: no mail has to mean "nothing new", not "nobody looked".  Nothing is upgraded by this.

Without ``--mail`` it only prints: nothing is sent, nothing is remembered.  Exit 1 = the lists could not be asked; the next night tries again.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

OSV = "https://api.osv.dev/v1"
ATTACKED = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
OWN = re.compile(r"motres|aerostator|motor[-_.]?ai", re.I)          # our own packages are not asked about
BATCH, MOST, FEWEST = 400, 40, 20
SILENT_S, DAY_S = 3 * 86400.0, 86400.0
SEVERE = ("critical", "high", "")                                   # "" = nobody has graded it yet

Package = Tuple[str, str, str]                                      # ecosystem, name, version


def read_list(lines: Iterable[str]) -> Dict[Package, Dict[str, Any]]:
    """``{package: {"places": [...], "build": only the build uses it}}`` of the host's list; a line that is not one is left out."""
    out: Dict[Package, Dict[str, Any]] = {}
    for line in lines:
        f = line.rstrip("\r\n").split("\t")
        if len(f) < 4 or not all(x.strip() for x in f[1:4]) or OWN.search(f[2]):
            continue
        name = re.sub(r"[-_.]+", "-", f[2]).lower() if f[1] == "PyPI" else f[2]
        p = out.setdefault((f[1], name, f[3]), {"places": [], "build": True})
        if f[0] not in p["places"]:
            p["places"].append(f[0])
        p["build"] = p["build"] and f[4:5] == ["build"]
    return out


# ── the two lists ────────────────────────────────────────────────────────────

def _http(url: str, body: Any = None) -> Any:
    req = urllib.request.Request(url, None if body is None else json.dumps(body).encode("utf-8"),
                                 {"Content-Type": "application/json", "User-Agent": "library-notes"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read(64_000_000))


def ask(packages: Iterable[Package], http: Callable[..., Any]) -> Dict[Package, List[str]]:
    """The notices that name each package in exactly this version."""
    out: Dict[Package, List[str]] = {}
    todo: List[Tuple[Package, Optional[str]]] = [(p, None) for p in sorted(packages)]
    while todo:
        now, todo = todo[:BATCH], todo[BATCH:]
        got = http(OSV + "/querybatch", {"queries": [
            {"package": {"ecosystem": p[0], "name": p[1]}, "version": p[2], **({"page_token": page} if page else {})} for p, page in now]})["results"]
        if len(got) != len(now):
            raise OSError("an incomplete answer")
        for (p, _page), r in zip(now, got):
            out.setdefault(p, []).extend(v["id"] for v in r.get("vulns") or [])
            if r.get("next_page_token"):
                todo.append((p, r["next_page_token"]))
    return out


def _notice(p: Package, rec: Dict[str, Any]) -> Dict[str, Any]:
    names = [rec["id"], *(rec.get("aliases") or [])]
    fixed = {e["fixed"] for a in rec.get("affected") or [] if str((a.get("package") or {}).get("name")).lower() == p[1].lower()
             for r in a.get("ranges") or [] if r.get("type") != "GIT" for e in r.get("events") or [] if e.get("fixed")}
    return {"id": rec["id"], "cve": next((x for x in sorted(names) if x.startswith("CVE-")), rec["id"]), "gone": bool(rec.get("withdrawn")),
            "grade": str((rec.get("database_specific") or {}).get("severity") or "").lower(), "fixed": sorted(fixed),
            "text": " ".join(str(rec.get("summary") or rec.get("details") or "").split())[:180]}


# ── what is new ──────────────────────────────────────────────────────────────

def compare(packages: Dict[Package, Dict[str, Any]], old: Dict[str, Any], http: Callable[..., Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """``(what the owner should hear of, the memory after it)``.  The memory: ``seen`` {"name|notice": CVE} and ``attacked`` ["name|CVE"]."""
    seen: Dict[str, str] = dict(old.get("seen") or {})
    told = set(old.get("attacked") or [])
    by_package = ask(packages, http)
    used = {str(v.get("cveID")) for v in http(ATTACKED)["vulnerabilities"]}
    fresh = [(p, i) for p, ids in by_package.items() for i in dict.fromkeys(ids) if "%s|%s" % (p[1], i) not in seen]
    wanted = sorted({i for _p, i in fresh})
    with ThreadPoolExecutor(8) as pool:
        records = dict(zip(wanted, pool.map(lambda i: http(OSV + "/vulns/" + i), wanted)))
    known = {"%s|%s" % (k.split("|")[0], cve) for k, cve in seen.items()}
    found: Dict[Tuple[Package, str], Dict[str, Any]] = {}
    for p, i in fresh:
        n = _notice(p, records[i])
        seen["%s|%s" % (p[1], i)] = n["cve"]
        if n["gone"] or "%s|%s" % (p[1], n["cve"]) in known:
            continue                                                # withdrawn, or the second list's text of a notice he has heard of
        have = found.setdefault((p, n["cve"]), dict(n, package=p))
        have.update({k: have[k] or n[k] for k in ("grade", "fixed")})
    for p, ids in by_package.items():                               # used in attacks: also one that was harmless until yesterday
        for i in ids:
            cve = seen["%s|%s" % (p[1], i)]
            key = "%s|%s" % (p[1], cve)
            if cve in used and key not in told:
                told.add(key)
                if (p, cve) not in found:
                    found[(p, cve)] = dict(_notice(p, http(OSV + "/vulns/" + i)), cve=cve, package=p)
                found[(p, cve)]["attacked"] = True
    order = {"critical": 0, "high": 1, "": 2}
    out = [dict(n, **packages[n["package"]]) for n in found.values()]
    return (sorted(out, key=lambda n: (not n.get("attacked"), order.get(n["grade"], 3), n["package"], n["cve"])),
            {"seen": seen, "attacked": sorted(told)})


def matters(n: Dict[str, Any]) -> bool:
    """Used in attacks, or a package that is itself the attack (MAL-): always.  Else critical / high / not graded, in software that runs."""
    return bool(n.get("attacked")) or n["id"].startswith("MAL-") or (not n["build"] and n["grade"] in SEVERE)


def sentence(n: Dict[str, Any]) -> str:
    where = ", ".join(sorted(n["places"])[:4]) + (", only for building the pages" if n["build"] else "")
    return "%s%s %s (%s): %s%s%s. %s https://osv.dev/vulnerability/%s" % (
        "USED IN ATTACKS NOW: " if n.get("attacked") else "MALICIOUS PACKAGE: " if n["id"].startswith("MAL-") else "", n["package"][1], n["package"][2], where, n["cve"],
        ", " + n["grade"] if n["grade"] else "", ", repaired in " + " / ".join(n["fixed"][:4]) if n["fixed"] else "", n["text"], n["id"])


# ── the mail ─────────────────────────────────────────────────────────────────

def _memory() -> Path:
    from motor_ai_sim.owner_report.send import root
    return root() / "library_notes.json"


def _mail(subject: str, lines: List[str]) -> Any:
    return SimpleNamespace(subject=subject, text="\n\n".join([subject, *lines, ""]),
                           html="<!doctype html><html lang=\"en\"><body style=\"font-family:sans-serif;font-size:15px\"><h1 style=\"font-size:18px\">%s</h1>%s"
                                "</body></html>" % (html.escape(subject), "".join("<p>%s</p>" % html.escape(x) for x in lines)))


def run(lines: Iterable[str], now: float, *, mail: bool = False, http: Callable[..., Any] = _http,
        send: Optional[Callable[[Any], Dict[str, Any]]] = None, say: Callable[[str], None] = print) -> int:
    from motor_ai_sim.json_store import load_dict, save_dict
    if send is None:
        from motor_ai_sim.owner_report.send import send_notice as send
    old = load_dict(_memory())
    packages = read_list(lines)
    try:
        if len(packages) < FEWEST:
            raise OSError("the list of what runs here is empty or cut off (%d packages)" % len(packages))
        notes, new = compare(packages, old, http)
    except Exception as exc:                                        # noqa: BLE001 - no answer, or one we do not understand
        say("library notes: not asked (%s: %s)" % (type(exc).__name__, str(exc)[:160]))
        since = float(old.get("asked_at") or 0.0)
        if mail and since and now - since > SILENT_S and now - float(old.get("silent_mail_at") or 0.0) > DAY_S - 3600:
            if send(_mail("Nobody has looked for new software notices for %d days" % ((now - since) // DAY_S), [
                    "The nightly check on this server cannot ask. Look there: journalctl -u motres-library-notes.service -n 30"])).get("sent"):
                old["silent_mail_at"] = now
                save_dict(_memory(), old)
        return 1
    tell = [n for n in notes if matters(n)]
    say("library notes: %d packages, %d notices known, %d new ones, %d to tell" % (len(packages), len(new["seen"]), len(notes), len(tell)))
    for n in tell:
        say("library notes: " + sentence(n))
    if not mail:
        return 0
    attacked = sum(1 for n in tell if n.get("attacked"))
    count = "%d%s" % (len(tell), ", %d of them used in attacks" % attacked if attacked else "")
    more = ["%d more of this kind are not listed." % (len(tell) - MOST)] if len(tell) > MOST else []
    if not old.get("asked_at"):
        note = _mail("The nightly check for software notices has started", [
            "It looked at %d packages. Serious notices open today: %s. From now on you hear only of new ones." % (len(packages), count)])
    elif tell:
        note = _mail("New software notices: " + count, [sentence(n) for n in tell[:MOST]] + more + [
            "A notice says that a version has a fault, not that the fault can be used here. What to do: let the assistant check these against our "
            "code and bring the repaired versions into the next release."])
    else:
        note = None
    if note is not None and not send(note).get("sent"):
        say("library notes: mail failed, the same ones are told tomorrow")
        return 1
    save_dict(_memory(), dict(new, asked_at=now))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="library_notes", description="New notices about the software that runs here (the list comes on standard input).")
    ap.add_argument("--mail", action="store_true", help="tell the owner what is new and remember it")
    return run(sys.stdin, time.time(), mail=ap.parse_args(argv).mail)


if __name__ == "__main__":
    sys.exit(main())
