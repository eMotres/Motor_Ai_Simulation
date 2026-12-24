#!/usr/bin/env python3
"""One call after a change of a die: queue the recompute of every configuration of the die whose stored results are stale - marked ``older_sheet`` by a whole-motor save (owner 2026-11-30) or solved on an older build (a sheet write through the admin route, a wire / material change; ``reason: older_build``).

    recompute-die "<die>"                       # dry run: the list and the jobs it would queue (nothing is created)
    recompute-die "<die>" --apply --recipe R.py # create ~/jobs/recompute-<die>-<config>/ and `motres-agent-job submit` it, one job per configuration

Who runs it: whoever saved the whole motor (rule: ``~/jobs/RULE_take_motor_save_same.md``).  The server never queues jobs itself.

Where the list comes from: ``GET /api/takes/recompute?die=`` (read-only; open to the agent accounts and the admins), through the site API under a leased agent
account: run it as ``agent-account run --session "<your session>" -- recompute-die "<die>"`` (that gives ``MOTRES_API`` and ``MOTRES_AGENT_KEY``; nothing is minted here,
no account is named in this file), or give ``--rows-file`` (the answer saved as JSON; also what the tests use).  Without a key the run is refused with the reason.
An EMPTY list ends the run: "nothing to recompute".

What one job does is the RECIPE (``--recipe``, a python file copied into the job folder as ``recipe.py``; the contract below).  The helper adds nothing to the
physics: the recipe is where the Simulation preset, the points, the coupled thermal + mechanics of the key points and the cogging (20 C, 120 steps or more) live.
A job has NO network, so it only computes and leaves its results in ``result.json`` (without that file the job counts as failed).  Saving into the SAME motor is the
second step: the session that holds the take reads ``result.json`` and saves through the site under ``agent-account run`` (``~/jobs/RECIPE_recompute_and_save.md``).
When a row of the older sheet is replaced the mark goes with it (the server files a fresh row); ``GET /api/takes/recompute`` is the check that the list is empty.

    python3 recipe.py --die "<die>" --config "<config>" --stale stale.json --out result.json

``stale.json`` = ``[{"config", "duty", "kind", "reason": "older_sheet" | "older_build", "older_sheet": {...} | "stored_build_sig": ...}]`` of that configuration; the recipe exits 0 when every row was recomputed and is in ``result.json``.
Every job starts with a fresh copy of the material and wire library.  A job of the same name that waits or runs is left alone; an older ``result.json`` becomes ``result.json.before``.
Priority ``background`` (nobody waits for it); the size of a job is ``--cpus`` / ``--mem`` (default 4 / 12)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

JOBS = Path(os.environ.get("RECOMPUTE_JOBS_DIR", str(Path.home() / "jobs")))


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower() or "x"


def plan(rows: List[dict]) -> List[dict]:
    """One entry per configuration, in name order: its stale rows, the duties and kinds they cover."""
    by: Dict[str, List[dict]] = {}
    for r in rows:
        by.setdefault(str(r["config"]), []).append(r)
    return [{"config": c, "rows": rs, "duties": sorted({x["duty"] for x in rs}), "kinds": sorted({x["kind"] for x in rs}),
             "reasons": sorted({str(x.get("reason") or "older_sheet") for x in rs})} for c, rs in sorted(by.items())]


def job_tag(die: str, config: str) -> str:
    """The folder and job name; the launcher takes 40 characters at most, a longer one ends in a check sum of the full names."""
    tag = "recompute-%s-%s" % (slug(die), slug(config))
    return tag if len(tag) <= 40 else "%s-%s" % (tag[:33].rstrip("-"), hashlib.sha256(("%s\n%s" % (die, config)).encode()).hexdigest()[:6])


def write_job(entry: dict, die: str, recipe: Path, session: str, cpus: int, mem: int) -> Path:
    """Create ``~/jobs/<tag>/`` for one configuration (job.json, stale.json, recipe.py, run.sh)."""
    tag = job_tag(die, entry["config"])
    d = JOBS / tag
    d.mkdir(parents=True, exist_ok=True)
    if (d / "result.json").exists():
        (d / "result.json").replace(d / "result.json.before")
    (d / "stale.json").write_text(json.dumps(entry["rows"], indent=1), encoding="utf-8")
    (d / "recipe.py").write_bytes(recipe.read_bytes())
    (d / "job.json").write_text(json.dumps({
        "schema": 1, "die": die, "configuration": entry["config"], "kind": "recompute", "session": session, "points_total": len(entry["rows"]), "result": "result.json",
        "note": "recompute after a whole-motor save (sheet changed): %s" % ", ".join(entry["duties"])}, indent=1), encoding="utf-8")
    run = d / "run.sh"
    run.write_text("#!/bin/bash\ncd /job\npython3 recipe.py --die %s --config %s --stale stale.json --out result.json\n" % (shlex.quote(die), shlex.quote(entry["config"])), encoding="utf-8")
    run.chmod(0o755)
    return d


Runner = Callable[[List[str]], "subprocess.CompletedProcess"]


def _run(cmd: List[str]) -> "subprocess.CompletedProcess":
    return subprocess.run(cmd, capture_output=True, text=True)


LAUNCHER = ["sudo", "-n", "motres-agent-job"]                   # -n: never wait for a password


def _last_line(r) -> str:
    return ((r.stdout or "").strip() or (r.stderr or "").strip()).split("\n")[-1]


def queue(entry: dict, die: str, recipe: Path, session: str, cpus: int, mem: int, run: Runner) -> str:
    """Create and submit the job of one configuration; returns "" or why it was not queued."""
    tag = job_tag(die, entry["config"])
    r = run(LAUNCHER + ["status", tag])
    try:
        busy = [x["state"] for x in json.loads(r.stdout or "[]") if x.get("state") in ("queued", "launching", "assigned", "running")]
    except (ValueError, KeyError, AttributeError, TypeError):
        busy = ["state unknown: " + _last_line(r)]
    if r.returncode != 0 or busy:                               # its folder is in use: never written over
        return "left alone, %s" % (busy[0] if busy else _last_line(r))
    d = write_job(entry, die, recipe, session, cpus, mem)
    for cmd in (["prep", tag], ["submit", tag, str(cpus), str(mem), "app", "background"]):      # prep: submit alone would keep the library copy of an earlier job
        r = run(LAUNCHER + cmd)
        if r.returncode != 0:
            return "%s failed: %s" % (cmd[0], _last_line(r) or "exit %d" % r.returncode)
    print("  %s: %s" % (d.name, _last_line(r) or "queued"))
    return ""


def fetch_rows(die: str, env: Optional[Dict[str, str]] = None, opener: Optional[Callable] = None) -> List[dict]:
    """The stale rows of the die from the site API, read-only, with the leased agent account's key (``MOTRES_API`` + ``MOTRES_AGENT_KEY``)."""
    import urllib.parse
    import urllib.request
    env = os.environ if env is None else env
    api, key = (env.get("MOTRES_API") or "").rstrip("/"), env.get("MOTRES_AGENT_KEY") or ""
    if not api or not key:
        raise SystemExit("no agent account: run it as  agent-account run --session \"<your session>\" -- recompute-die ...  (or give --rows-file)")
    req = urllib.request.Request("%s/api/takes/recompute?die=%s" % (api, urllib.parse.quote(die, safe="")), headers={"Authorization": "Bearer " + key})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=120) as r:
            return json.loads(r.read().decode())["rows"]
    except Exception as exc:                                    # noqa: BLE001 - say what failed, never the key
        raise SystemExit("the list could not be read: %s" % type(exc).__name__ + (" %s" % getattr(exc, "code", "") if hasattr(exc, "code") else ""))


def main(argv: Optional[List[str]] = None, run: Runner = _run) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("die")
    ap.add_argument("--apply", action="store_true", help="create the job folders and queue them (default: dry run)")
    ap.add_argument("--recipe", help="the python file one job runs (see the module text)")
    ap.add_argument("--rows-file", help="the list as JSON (or the site's whole answer) instead of asking the site")
    ap.add_argument("--session", default="US · software")
    ap.add_argument("--cpus", type=int, default=4)
    ap.add_argument("--mem", type=int, default=12)
    a = ap.parse_args(argv)
    rows = json.loads(Path(a.rows_file).read_text(encoding="utf-8")) if a.rows_file else fetch_rows(a.die)
    if isinstance(rows, dict):                                  # the site's whole answer, as saved
        rows = rows["rows"]
    jobs = plan(rows)
    if not jobs:
        print("nothing to recompute: %s has no result marked 'older sheet' and none solved on an older build." % a.die)
        return 0
    print("%s: %d stored result(s) of %d configuration(s) are stale:" % (a.die, len(rows), len(jobs)))
    for j in jobs:
        print("  %-30s %2d rows  duties: %s  kinds: %s  why: %s  -> job %s (%d cpus, %d GB, background)" % (j["config"], len(j["rows"]), ", ".join(j["duties"]), ", ".join(j["kinds"]),
              ", ".join(j["reasons"]), job_tag(a.die, j["config"]), a.cpus, a.mem))
    if not a.apply:
        print("dry run: nothing created. Add --apply --recipe <file> to queue one job per configuration.")
        return 0
    if not a.recipe or not Path(a.recipe).is_file():
        print("--apply needs --recipe <file>: the job's compute + save steps are the recipe's (see the module text).", file=sys.stderr)
        return 2
    tags = [job_tag(a.die, j["config"]) for j in jobs]
    not_queued = {}
    for j, tag in zip(jobs, tags):
        why = "two configurations give this job name" if tags.count(tag) > 1 else queue(j, a.die, Path(a.recipe), a.session, a.cpus, a.mem, run)
        if why:
            not_queued[j["config"]] = "%s: %s" % (tag, why)
    for config, why in not_queued.items():
        print("NOT queued: %s (%s)" % (config, why), file=sys.stderr)
    return 1 if not_queued else 0


if __name__ == "__main__":
    sys.exit(main())
