"""Promote (save), report and approval of a TAKE (owner 2026-11-30: «сохраняется тот же мотор, который взял»; take layer part 3).

The holder works in a layer (``takes/<id>/``: ``dies/<die>/`` = his copy of the die's YAML documents, ``.duty_results.json`` = his copy of the stored results, ``taken/`` =
the baseline both were seeded from).  This module answers three questions about that layer and does the one write:

* :func:`change_list` - what did the holder change in the YAML files (keys, with before / after), is it a DESIGN change (needs an approval tied to the hash of this
  list) or only a recompute of the motor as stored (the holder saves it himself), and does the change stay inside what the take covers;
* :func:`results_diff` / :func:`report` - the same content as the owner reads it in the app, with before / after of every stored duty result that changed;
* :func:`promote` - the ONE write into the catalogue: only the files the take covers and whose hash differs from the seed, the stored results of the covered
  configurations and their field folders; refused when the catalogue copy changed since the take, when the live machine is not the taken motor, or when a design
  change has no approval; history backup first, tmp + rename, then a post-check that nothing else under ``dies/`` changed (else everything is rolled back).

Nothing here is reached by anybody but the routes of ``routes/takes.py``; the registry itself is ``takes.py``."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import os
import re
import shutil

import yaml
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from motor_ai_sim import takes as _tk
from motor_ai_sim.takes import TakeError

log = logging.getLogger(__name__)

#: Top-level keys of a die / configuration document that are bookkeeping, not design: a change of ONLY these does not make a take a design change.  Every other key is
#: design (conservative: an unknown key needs the approval).
#: ``cogging`` is the computed cogging result stored beside the duties (build_sig, computed_at, pkpk_Nm, waveform, runtime_s, solver ...): a recompute rewrites it and it
#: sets no design target.  The ``duties`` block (targets, currents) stays design.
BOOKKEEPING_KEYS = frozenset({"thumb_svg", "thumb_tag", "updated_at", "modified_at", "last_saved", "cogging"})

#: What a stored result row is summarised by in the report (the numbers an owner looks at first).
_HEADLINE_FIRST = ("torque", "eff", "ripple", "loss", "power", "temp", "mass", "rpm", "current", "t_max", "sf")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _shared_die(die: str) -> Path:
    from motor_ai_sim import workspace as _ws
    return Path(str(_ws.shared_root())) / "dies" / str(die)


def taken_dir(take_id: str) -> Path:
    return _tk.layer_dir(take_id) / "taken"


# ── the YAML change list ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def yaml_diff(a: Any, b: Any, path: Tuple[str, ...] = ()) -> List[Tuple[Tuple[str, ...], Any, Any]]:
    """Leaf-wise differences of two parsed documents: ``[(path, before, after)]``; a list is one leaf."""
    if isinstance(a, dict) and isinstance(b, dict):
        out: list = []
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                out.append((path + (str(k),), None, b[k]))
            elif k not in b:
                out.append((path + (str(k),), a[k], None))
            else:
                out.extend(yaml_diff(a[k], b[k], path + (str(k),)))
        return out
    return [] if a == b else [(path, a, b)]


def _load(p: Path) -> Any:
    """The document, parsed once per version of the file (``fscache``, a private copy): a save checks the same files twice, the second time
    while every other save of the catalogue waits, and the biggest configuration costs the plain reader 5 s each time."""
    from motor_ai_sim import fscache
    try:
        return fscache.read_yaml(p) or {}
    except (OSError, ValueError, yaml.YAMLError):
        return {}


def _group(file: str, path: Tuple[str, ...]) -> str:
    if file == "die.yaml":
        return "die"
    return "materials" if path and path[0] == "materials" else "configuration"


def _covers_file(take: dict, name: str) -> Optional[str]:
    """``None`` when the take may change this file, else the refusal code: ``needs_whole_motor_take`` for ``die.yaml`` and ``not_covered`` for another configuration."""
    if take.get("scope") == "die":
        return None
    if name == "die.yaml":
        return "needs_whole_motor_take"
    return None if name == "%s.yaml" % take.get("config") else "not_covered"


def change_list(take: dict) -> dict:
    """What the holder changed in his copy of the die files, against the baseline taken with it.

    ``files`` = what a promote would write (changed / added / removed, inside the take's cover); ``ignored`` = files outside the cover that differ only in bookkeeping keys
    (never written); ``violations`` = files outside the cover with a design change (a promote is refused: 409 ``needs_whole_motor_take`` / ``not_covered``);
    ``keys`` = every changed key with its group (die / configuration / materials), before and after; ``design`` = at least one design key or a file added / removed;
    ``hash`` = the approval binds to it (the promoted files' content and the key changes)."""
    tid = take["id"]
    die = str(take["die"])
    base = taken_dir(tid) / die
    cur = _tk.dies_layer_dir(tid) / die
    files: list = []
    ignored: list = []
    violations: list = []
    keys: list = []
    for ch in _tk.layer_changes(tid):
        name, status = ch["file"], ch["status"]
        before = _load(base / name) if status != "added" else None
        after = _load(cur / name) if status != "removed" else None
        if status == "changed":
            diffs = yaml_diff(before, after)
        else:                                               # a whole file appears / goes: one design entry
            diffs = [((), before, after)]
        rows = [{"file": name, "group": _group(name, p), "path": ".".join(p), "before": b, "after": a,
                 "design": bool(status != "changed" or (p and p[0] not in BOOKKEEPING_KEYS))} for p, b, a in diffs]
        why = _covers_file(take, name)
        if why is None:
            files.append({**ch, "after_sha": _sha((cur / name).read_bytes()) if status != "removed" else None})
            keys.extend(rows)
        elif any(r["design"] for r in rows):
            violations.append({**ch, "code": why})
        else:
            ignored.append(ch)
    rn = take.get("rename") if isinstance(take.get("rename"), dict) else None
    if rn:                                                  # the new name is a change of the take: read and approved with the rest
        keys.append({"file": "%s.yaml" % rn["config"], "group": "configuration", "path": "name (rename)", "before": rn["config"], "after": rn["to"], "design": True})
    design = any(r["design"] for r in keys)
    identity = _identity_changes(keys, cur)
    h = hashlib.sha256(json.dumps({"take": tid, "rename": rn and [rn["config"], rn["to"]], "files": [(f["file"], f["status"], f["after_sha"]) for f in files], "keys": [(k["file"], k["path"], k["before"], k["after"]) for k in keys]},
                                  sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return {"files": files, "ignored": ignored, "violations": violations, "keys": keys, "design": design, "class": "design" if design else "recompute", "hash": h, "rename": rn, "identity": identity}


_IDENTITY_KEYS = ("stator_diameter", "num_seg", "num_slots_per_segment", "num_poles_per_segment")


def _identity_changes(keys: list, layer_die_dir: Path) -> list:
    """The die's IDENTITY keys the change list moves (``die.yaml`` ``geometry.<key>``), as ``[{key, before, after}]``; a change of ``num_poles_per_segment`` also
    carries the pole count (``poles``: segments x poles per segment, old -> new).  Empty when the lamination keeps its identity."""
    out = []
    for r in keys:
        if r["file"] == "die.yaml" and r["path"].startswith("geometry.") and r["path"][9:] in _IDENTITY_KEYS and r["before"] != r["after"]:
            out.append({"key": r["path"][9:], "before": r["before"], "after": r["after"]})
    pp = next((x for x in out if x["key"] == "num_poles_per_segment"), None)
    if pp is not None:
        try:
            seg = int(float((_load(layer_die_dir / "die.yaml").get("geometry") or {}).get("num_seg")))
            pp["poles"] = {"before": seg * int(float(pp["before"])), "after": seg * int(float(pp["after"]))}
        except (TypeError, ValueError):
            pass
    return out


# ── the results ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _ledger(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _covered_configs(take: dict, *docs: dict) -> List[str]:
    if take.get("scope") != "die":
        return [str(take["config"])]
    out: set = set()
    for d in docs:
        out.update(((d.get("results") or {}).get(str(take["die"])) or {}).keys())
    return sorted(out)


#: Blocks of a stored row that hold bookkeeping or whole curves, not the numbers an owner reads
_HEADLINE_SKIP = frozenset({"solver", "designation", "geometry_fingerprint", "history", "alt_carriers", "reference_sine", "fp2"})
HEADLINE_MAX = 16
#: ``shaft`` alone would also find ``shaft_conv`` and the watts of a ``shaft_context``; the page (web/src/lib/takes.ts) asks for the same names
_SHAFT_TORQUE = re.compile(r"(^|\.)(t_shaft(_[a-z]+)?_nm|shaft_torque(_nm)?)$", re.I)
_APPROVER_KEYS = (("efficiency",), _SHAFT_TORQUE, ("total_loss", "loss"), ("v_line_peak",), ("ripple",), ("current_dens", "j_rms", "j_max", "j_phase"))


def _scalars(d: dict, prefix: str, depth: int, out: Dict[str, Any]) -> None:
    for k, v in d.items():
        name = prefix + str(k)
        if str(k) in _HEADLINE_SKIP or str(k).endswith("_at"):
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[name] = v
        elif isinstance(v, dict) and depth > 0:
            _scalars(v, name + ".", depth - 1, out)


def _rank(name: str) -> tuple:
    low = name.lower()
    hit = [i for i, w in enumerate(_HEADLINE_FIRST) if w in low]
    return (min(hit) if hit else len(_HEADLINE_FIRST), name.count("."), name)


def headline(entry: Any) -> Dict[str, Any]:
    """The numbers an owner reads first from a stored result row: the scalars of the row and of its blocks (``em.torque_Nm``, ``point.rpm``, the temperatures of a
    ``limited`` block ... two levels deep; a stored coupled row keeps its numbers in such blocks), torque / efficiency / ripple / loss / power / temperature first,
    at most ``HEADLINE_MAX``.  Dotted names say which block."""
    if not isinstance(entry, dict):
        return {}
    nums: Dict[str, Any] = {}
    _scalars(entry, "", 2, nums)
    out = {k: nums[k] for k in sorted(nums, key=_rank)[:HEADLINE_MAX]}
    # the numbers an approver reads (owner 2026-12-08): efficiency, shaft torque, loss, V line peak, ripple, J - one each, added when the cut above dropped them
    for words in _APPROVER_KEYS:
        named = (lambda k: bool(words.search(k))) if isinstance(words, re.Pattern) else (lambda k: any(w in k.lower() for w in words))
        if any(named(k) for k in out):
            continue
        hit = next((k for k in sorted(nums, key=_rank) if named(k)), None)
        if hit is not None:
            out[hit] = nums[hit]
    return out


def results_diff(take: dict) -> List[dict]:
    """Every stored duty result of the covered configurations that differs between the baseline and the holder's ledger: ``{config, duty, kind, status, before, after,
    before_at, after_at, entry}`` (``entry`` = the row itself, what a promote files)."""
    tid, die = take["id"], str(take["die"])
    now = _ledger(_tk.ledger_path(tid))
    was = _ledger(taken_dir(tid) / "ledger.json")
    out: list = []
    for cfg in _covered_configs(take, now, was):
        a = (((was.get("results") or {}).get(die)) or {}).get(cfg) or {}
        b = (((now.get("results") or {}).get(die)) or {}).get(cfg) or {}
        for duty in sorted(set(a) | set(b)):
            for kind in sorted(set(a.get(duty) or {}) | set(b.get(duty) or {})):
                x, y = (a.get(duty) or {}).get(kind), (b.get(duty) or {}).get(kind)
                if x == y:
                    continue
                out.append({"config": cfg, "duty": duty, "kind": kind, "status": "added" if x is None else "removed" if y is None else "changed",
                            "before": headline(x), "after": headline(y), "before_at": (x or {}).get("computed_at") or (x or {}).get("recorded_at"),
                            "after_at": (y or {}).get("computed_at") or (y or {}).get("recorded_at"), "entry": y})
    return out


def older_sheet_rows(die: str) -> List[dict]:
    """Stored results of the catalogue that still carry the ``older_sheet`` mark (a whole-motor save changed the sheet; the row is replaced by a recompute)."""
    from motor_ai_sim import duty_results as _dr
    out: list = []
    node = ((_ledger(_dr.shared_store_path()).get("results") or {}).get(str(die))) or {}
    for cfg, duties in node.items():
        for duty, kinds in (duties or {}).items():
            for kind, e in (kinds or {}).items():
                if isinstance(e, dict) and e.get("older_sheet"):
                    out.append({"config": cfg, "duty": duty, "kind": kind, "older_sheet": e["older_sheet"]})
    return out


def stale_build_rows(die: str) -> List[dict]:
    """Stored duty results of the catalogue's configurations of ``die`` that were solved on ANOTHER BUILD than the configuration's current one (the "computed on an older build"
    amber chip: a die key, the wire stack, the materials changed after the result was stored; ``routes.family.stored_build_stale``).  A result without a stamp is unknown, not stale.
    The other kind of stale row (``older_sheet``) is set by a whole-motor save; an admin's sheet write (PATCH /die/{die}/geometry) only moves the build, so these are the rows it leaves."""
    from fastapi import HTTPException
    from motor_ai_sim.routes import family as _fam
    out: list = []
    try:
        d = _fam._ws_resolve_die_dir(str(die), prefer_shared=True) if _fam._ws_layering() else None
        d = d or _fam._die_dir(die)
        die_doc = _fam._load_yaml(d / "die.yaml", "die")
    except HTTPException:                                    # no such die in the catalogue: nothing is stale there
        return out
    for p in sorted(d.glob("*.yaml")):
        if p.name == "die.yaml":
            continue
        cfg_doc = _fam._load_yaml(p, "configuration")
        for du in cfg_doc.get("duties") or []:
            name = str(du.get("name") or "") if isinstance(du, dict) else ""
            if name and _fam.stored_build_stale(die_doc, cfg_doc, name) is True:
                res = du.get("result") if isinstance(du.get("result"), dict) else {}
                out.append({"config": p.stem, "duty": name, "kind": "duty result", "reason": "older_build", "stored_build_sig": res.get("build_sig")})
    return out


def material_warnings(take: dict, files: list) -> list:
    """Duties the holder saved in his copy whose OWN material picks (``duties[].materials``, what the solve ran with) differ from the configuration's ``materials``.

    A duty save that is not "from the current machine" stores the duty's materials but leaves the configuration's assignment alone (only an explicit configuration save or a
    save from the live machine adopts them), so a promote can carry results solved with one magnet next to a configuration that still names another: the next recompute of
    the catalogue configuration would use the old one.  Warning only (not part of the approval hash): ``[{file, config, duty, key, duty_value, config_value}]``."""
    out: list = []
    cur = _tk.dies_layer_dir(take["id"]) / str(take["die"])
    for f in files:
        name = f["file"]
        if f.get("status") == "removed" or name == "die.yaml" or not name.endswith(".yaml"):
            continue
        try:
            doc = _load(cur / name)
        except Exception:                                   # noqa: BLE001 - an unreadable file is the change list's business, not a warning's
            continue
        mats = doc.get("materials") if isinstance(doc.get("materials"), dict) else {}
        for d in doc.get("duties") or []:
            dm = d.get("materials") if isinstance(d, dict) and isinstance(d.get("materials"), dict) else {}
            for k, v in sorted(dm.items()):
                if v and mats.get(k) and v != mats.get(k):
                    out.append({"file": name, "config": doc.get("name") or name[:-5], "duty": d.get("name"), "key": k, "duty_value": v, "config_value": mats.get(k)})
    return out


def superseded_run_rows(take: dict, results: list) -> list:
    """Duties whose coupled result this take changes while the saved run record in the holder's copy is still the older one: the catalogue row would keep showing the old
    numbers after the save.  Warning only (not part of the approval hash): ``[{config, duty, drive, recorded_at, reason, coupled_at}]``."""
    from motor_ai_sim import run_currency as _rc
    from motor_ai_sim.routes import family as _fam
    die, led, out = str(take["die"]), _ledger(_tk.ledger_path(take["id"])), []

    def read(name: str) -> dict:
        p = _tk.dies_layer_dir(take["id"]) / die / name
        return _load(p if p.is_file() else _shared_die(die) / name)
    for cfg, duty in sorted({(r["config"], r["duty"]) for r in results if r["kind"] == "coupled" and r["status"] != "removed"}):
        try:
            doc, slots = read("%s.yaml" % cfg), 0
            slots = _fam._slots_of(read("die.yaml"), doc)
        except Exception:                                   # noqa: BLE001 - an unreadable file is the change list's business, not a warning's
            continue
        entry = next((d for d in doc.get("duties") or [] if isinstance(d, dict) and str(d.get("name")) == duty), None)
        kinds = ((((led.get("results") or {}).get(die)) or {}).get(cfg) or {}).get(duty)
        card = (((entry or {}).get("materials") or {}).get("slot") or (doc.get("materials") or {}).get("slot")
                or (read("die.yaml").get("materials") or {}).get("slot"))
        out += [{"config": cfg, "duty": duty, **r} for r in _rc.rows(entry, kinds, slots, card)]
    return out


def report(take: dict) -> dict:
    """What the owner reads in the app, and what the approver approves (its ``hash``)."""
    cl = change_list(take)
    res = [{k: v for k, v in r.items() if k != "entry"} for r in results_diff(take)]
    approval = take.get("approval") or None
    lines: list = []
    for k in cl["keys"]:
        lines.append("%s: %s  %s -> %s" % (k["group"], ("%s / %s" % (k["file"], k["path"])) if k["path"] else k["file"], _short(k["before"]), _short(k["after"])))
    for r in res:
        lines.append("result %s / %s / %s (%s): %s -> %s" % (r["config"], r["duty"], r["kind"], r["status"], _short(r["before"]), _short(r["after"])))
    warnings = material_warnings(take, cl["files"])
    for w in warnings:
        lines.insert(0, "WARNING: %s / duty %s was solved with %s %s, the configuration still names %s - a recompute of the catalogue configuration would use %s" % (w["config"], w["duty"], w["key"], w["duty_value"], w["config_value"], w["config_value"]))
    older = superseded_run_rows(take, res)
    for w in older:
        lines.insert(0, "WARNING: %s / duty %s: the saved run (%s, %s) is older than the coupled result of this take; the catalogue row keeps showing the old numbers until the run is saved" % (
            w["config"], w["duty"], w["drive"], w["recorded_at"]))
    for i in cl["identity"]:
        lines.insert(0, "IDENTITY: %s %s -> %s" % (i["key"], i["before"], i["after"]) + ((" (poles %s -> %s)" % (i["poles"]["before"], i["poles"]["after"])) if i.get("poles") else ""))
    for v in cl["violations"]:
        lines.append("REFUSED %s (%s): %s" % (v["file"], v["status"], "the whole motor must be taken for a die-level change" if v["code"] == "needs_whole_motor_take" else "another configuration is not covered by this take"))
    return {"take": _tk.view(take), "class": cl["class"], "hash": cl["hash"], "files": cl["files"], "ignored": cl["ignored"], "violations": cl["violations"], "keys": cl["keys"], "identity": cl["identity"], "warnings": warnings, "superseded_runs": older,
            "results": res, "approved": bool(approval and approval.get("hash") == cl["hash"]), "approval": approval, "lines": lines,
            "needs_approval": cl["design"], "older_sheet_after_save": bool(take.get("scope") == "die" and cl["design"] and any(f["file"] == "die.yaml" for f in cl["files"]))}


def _short(v: Any, n: int = 90) -> str:
    s = json.dumps(v, default=str, ensure_ascii=False) if not isinstance(v, str) else v
    return s if len(s) <= n else s[:n - 1] + "…"


# ── approval ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def approve(take: dict, by: str, digest: str) -> dict:
    """Record the approver's yes for THIS change list.  ``TakeError`` 409 ``hash_mismatch`` when the layer changed since the approver looked at the report."""
    cl = change_list(take)
    if digest != cl["hash"]:
        raise TakeError("hash_mismatch", "The change list changed since you read the report: read it again.", extra={"hash": cl["hash"]})
    if not cl["design"]:
        raise TakeError("nothing_to_approve", "This take changes no design key: the holder saves a recompute himself.", status=409)
    appr = {"by": by, "hash": digest, "at": _tk._now()}
    _tk.update(take["id"], approval=appr)
    _tk.audit("approve", by, take=take["id"], die=take["die"], config=take.get("config"), hash=digest)
    return appr


# ── promote ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _snapshot(root: Path) -> Dict[str, Tuple[int, int]]:
    """``{relative path: (mtime_ns, size)}`` of every file under ``dies/`` outside ``.history`` and hidden top-level entries."""
    out: Dict[str, Tuple[int, int]] = {}

    def walk(d: Path, rel: str) -> None:
        try:
            with os.scandir(d) as it:
                for e in it:
                    r = (rel + "/" + e.name) if rel else e.name
                    if not rel and e.name.startswith("."):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        walk(Path(e.path), r)
                    else:
                        st = e.stat(follow_symlinks=False)
                        out[r] = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            return
    walk(root, "")
    return out


def _allowed(rel: str, die: str, files: List[str], runs: List[Tuple[str, str]]) -> bool:
    if rel in {"%s/%s" % (die, f) for f in files}:
        return True
    return any(rel == "%s/runs/%s/%s" % (die, c, n) or rel.startswith("%s/runs/%s/%s/" % (die, c, n)) for c, n in runs)


@contextlib.contextmanager
def _promote_lock():
    from motor_ai_sim import workspace as _ws
    p = Path(str(_ws.shared_root())) / ".take-promote.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a+b") as fh:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield


def _rename_problem(take: dict, rn: dict) -> Optional[str]:
    """Why the asked rename cannot be done on the catalogue now (None = it can): the configuration is covered by the take and still exists, the new name is free."""
    cfg, new, die = str(rn.get("config")), str(rn.get("to")), str(take["die"])
    if take.get("scope") != "die" and cfg != str(take.get("config")):
        return "This take covers configuration '%s' only; it cannot rename '%s'." % (take.get("config"), cfg)
    sd = _shared_die(die)
    if not (sd / ("%s.yaml" % cfg)).is_file():
        return "Configuration '%s' is not in the catalogue any more." % cfg
    for p in sd.glob("*.yaml"):
        if p.name != "die.yaml" and p.stem != cfg and p.stem.casefold() == new.casefold():
            return "Configuration '%s' already exists under die '%s'." % (p.stem, die)
    return None


def plan(take: dict) -> dict:
    """Everything a promote would do, checked (no write): ``{cl, results, runs, problems}``.  ``problems`` are the refusals in the order they are raised."""
    from motor_ai_sim import duty_results as _dr
    die = str(take["die"])
    cl = change_list(take)
    res = results_diff(take)
    problems: list = []
    if cl["violations"]:
        v = cl["violations"][0]
        problems.append((v["code"], "%s changed in the take, but a %s take covers %s only." % (v["file"], take.get("scope") or "config", ("configuration '%s'" % take.get("config")) if take.get("scope") != "die" else "the die"),
                         {"violations": cl["violations"]}))
    base = (_tk.layer_manifest(take["id"]).get("baseline")) or {}
    sd = _shared_die(die)
    drift = [f["file"] for f in cl["files"] if f["status"] != "added" and (not (sd / f["file"]).is_file() or _sha((sd / f["file"]).read_bytes()) != base.get(f["file"]))] + \
            [f["file"] for f in cl["files"] if f["status"] == "added" and (sd / f["file"]).exists()]
    if drift:
        problems.append(("catalog_changed", "The catalogue copy of %s changed since it was taken (%s). Discard this take and take it again." % (die, ", ".join(drift)), {"files": drift}))
    # the catalogue's stored results of the covered configurations must still be what the take was seeded from
    was = _ledger(taken_dir(take["id"]) / "ledger.json")
    shared = _ledger(_dr.shared_store_path())
    cfgs = _covered_configs(take, was, _ledger(_tk.ledger_path(take["id"])))
    rdrift = [c for c in cfgs if _digest((((shared.get("results") or {}).get(die)) or {}).get(c) or {}) != _digest((((was.get("results") or {}).get(die)) or {}).get(c) or {})]
    if rdrift:
        problems.append(("catalog_changed", "The stored results of %s / %s changed in the catalogue since it was taken." % (die, ", ".join(rdrift)), {"configs": rdrift}))
    # runs / field folders of the covered configurations
    runs: List[Tuple[str, str]] = []
    for c in cfgs:
        rd = _tk.dies_layer_dir(take["id"]) / die / "runs" / c
        if rd.is_dir():
            runs.extend((c, e.name) for e in sorted(rd.iterdir()))
    rn = cl.get("rename")
    if rn:
        why = _rename_problem(take, rn)
        if why:
            problems.append(("rename_refused", why, {"rename": rn}))
    appr = take.get("approval") or {}
    if cl["design"] and appr.get("hash") != cl["hash"]:
        problems.append(("approval_required", "This take changes the design (%s). An approver reads the report and approves it first (POST /api/take/%s/approve)." %
                         (", ".join(sorted({k["file"] + ":" + k["path"] for k in cl["keys"] if k["design"]}))[:300], take["id"]), {"hash": cl["hash"]}))
    return {"cl": cl, "results": res, "runs": runs, "configs": cfgs, "problems": problems}


def promote(take: dict, by: str, *, live_ok: bool, dry_run: bool = False) -> dict:
    """Write the take into the catalogue (see the module text).  ``TakeError`` with a stable code on every refusal; the catalogue is unchanged unless the answer is ok."""
    p = plan(take)
    if not live_ok:
        p["problems"].insert(0, ("target_not_live", "The machine loaded in this workspace is not the taken motor with the working copy: load it first.", {}))
    rn = p["cl"].get("rename")
    summary = {"die": take["die"], "config": take.get("config"), "rename": rn and {"from": rn["config"], "to": rn["to"]}, "scope": take.get("scope"), "class": p["cl"]["class"], "hash": p["cl"]["hash"],
               "files": [{"file": f["file"], "status": f["status"]} for f in p["cl"]["files"]], "results": len(p["results"]), "runs": ["%s/%s" % r for r in p["runs"]]}
    older = superseded_run_rows(take, p["results"])
    if older:
        summary["superseded_runs"] = older
    if p["problems"]:
        code, msg, extra = p["problems"][0]
        if dry_run:
            return {"ok": False, "dry_run": True, "problems": [{"code": c, "message": m, **e} for c, m, e in p["problems"]], **summary}
        raise TakeError(code, msg, extra={**extra, "problems": [{"code": c, "message": m} for c, m, _ in p["problems"]]})
    if dry_run:
        if rn:                                              # what the rename would touch (nothing is written): the plan of the one executor
            from motor_ai_sim.routes import family as _fam
            from motor_ai_sim import config_move as _cm
            try:
                pl = _fam.take_config_rename(str(take["die"]), rn["config"], rn["to"], by, dry=True)
                summary["rename_plan"] = {"changes": pl.get("changes"), "manual": pl.get("manual")}
            except _cm.MoveBlocked as exc:
                return {"ok": False, "dry_run": True, "problems": [{"code": "rename_refused", "message": str(exc)}], **summary}
        return {"ok": True, "dry_run": True, "problems": [], **summary}
    # The catalogue first (one save at a time, ``catalog_lock``), then the promotion: `_apply` compares the whole tree before and after its own
    # writes, so a save of ANY other motor in between looked like a change outside this take and rolled everything back.
    from motor_ai_sim.catalog_lock import hold as _catalog_save
    with _catalog_save("the save of a take"), _promote_lock():
        again = plan(take)                                    # the checks again under the lock: nobody else promoted meanwhile
        if again["problems"]:
            code, msg, extra = again["problems"][0]
            raise TakeError(code, msg, extra=extra)
        done = _apply(take, by, again)
    return {"ok": True, "dry_run": False, **summary, **done}


def _apply(take: dict, by: str, p: dict) -> dict:
    from motor_ai_sim import duty_results as _dr
    tid, die = take["id"], str(take["die"])
    cl = p["cl"]
    sd = _shared_die(die)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    note = "take-%s" % tid
    hist = sd.parent / ".history" / die
    hist.mkdir(parents=True, exist_ok=True)
    layer = _tk.dies_layer_dir(tid) / die
    files = [f["file"] for f in cl["files"]]
    before = _snapshot(sd.parent)
    undo: list = []
    backups: list = []

    def rollback(why: str):
        for fn in reversed(undo):
            try:
                fn()
            except Exception:                               # noqa: BLE001 - keep undoing the rest
                log.exception("take promote: an undo step failed (%s)", why)

    try:
        sd.mkdir(parents=True, exist_ok=True)
        # 1. the YAML documents: backup, tmp, rename
        for f in cl["files"]:
            dst = sd / f["file"]
            old = dst.read_bytes() if dst.is_file() else None
            if old is not None:
                b = hist / ("%s.%s.%s.yaml" % (Path(f["file"]).stem, stamp, note))
                b.write_bytes(old)
                backups.append(str(b))
            if f["status"] == "removed":
                dst.unlink()
            else:
                tmp = dst.with_name(dst.name + ".take-tmp")
                tmp.write_bytes((layer / f["file"]).read_bytes())
                os.replace(tmp, dst)
            undo.append((lambda d=dst, o=old: (d.write_bytes(o) if o is not None else (d.unlink() if d.exists() else None))))
        # 2. the field / run folders of the covered configurations
        for c, name in p["runs"]:
            src = layer / "runs" / c / name
            dst = sd / "runs" / c / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            stage = dst.with_name(name + ".take-new")
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True) if stage.is_dir() else stage.unlink()
            shutil.copytree(src, stage) if src.is_dir() else shutil.copy2(src, stage)
            old = None
            if dst.exists():
                old = hist / "runs" / c / ("%s.%s.%s" % (name, stamp, note))
                old.parent.mkdir(parents=True, exist_ok=True)
                os.replace(dst, old)
                backups.append(str(old))
            os.replace(stage, dst)

            def _undo(d=dst, o=old):
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink()
                if o is not None and Path(o).exists():
                    os.replace(o, d)
            undo.append(_undo)
        # 3. the stored results
        marked = _merge_ledger(take, p, stamp, note, hist, undo, backups)
        # 4. nothing else under dies/ moved
        after = _snapshot(sd.parent)
        moved = sorted(r for r in set(before) | set(after) if before.get(r) != after.get(r) and not _allowed(r, die, files, p["runs"]))
        if moved:
            raise TakeError("post_check_failed", "A file outside this take changed during the save (%s); everything was rolled back." % ", ".join(moved[:5]), status=500, extra={"files": moved[:20]})
        # 5. the asked rename, LAST (its own transaction; a failure undoes it and then everything above)
        rn = cl.get("rename")
        if rn:
            from motor_ai_sim.routes import family as _fam
            from motor_ai_sim import config_move as _cm
            try:
                renamed = _fam.take_config_rename(die, rn["config"], rn["to"], by, dry=False)
            except _cm.MoveBlocked as exc:
                raise TakeError("rename_refused", str(exc), status=409)
    except Exception:
        rollback("promote failed")
        raise
    _tk.close_saved(tid, by, summary={"files": files, "results": len(p["results"]), "older_sheet_marked": marked, "hash": cl["hash"]})
    _tk.discard_layer(tid)
    return {"saved": True, "renamed": ({"from": rn["config"], "to": rn["to"], "backup": renamed.get("backup"), "manual": renamed.get("manual")} if rn else None), "backups": backups, "older_sheet_marked": marked, "to_recompute": [{"config": c, "reason": "sheet changed"} for c in sorted({m["config"] for m in older_sheet_rows(die)})] if marked else []}


def _merge_ledger(take: dict, p: dict, stamp: str, note: str, hist: Path, undo: list, backups: list) -> int:
    """File the holder's changed rows (and their history) into the catalogue's ledger under its lock; after a whole-motor save with a changed sheet, mark every row of
    the die that was NOT recomputed ``older_sheet``.  Returns the number of rows marked."""
    from motor_ai_sim import duty_results as _dr
    die = str(take["die"])
    mine = _ledger(_tk.ledger_path(take["id"]))
    sheet_changed = bool(take.get("scope") == "die" and any(f["file"] == "die.yaml" for f in p["cl"]["files"]) and p["cl"]["design"])
    touched = {(r["config"], r["duty"], r["kind"]) for r in p["results"]}
    if not p["results"] and not sheet_changed:
        return 0
    marked = 0
    with _dr.using_store(_dr.shared_store_path()):
        with _dr._store_write_lock():
            doc = _dr.read_all()
            old_nodes = {b: copy.deepcopy(((doc.get(b) or {}).get(die)) or {}) for b in ("results", "history")}
            bk = hist / ("results.%s.%s.json" % (stamp, note))
            bk.write_text(json.dumps(old_nodes, default=str), encoding="utf-8")
            backups.append(str(bk))
            res = doc.setdefault("results", {}).setdefault(die, {})
            hs = doc.setdefault("history", {}).setdefault(die, {})
            for r in p["results"]:
                c, d, k = r["config"], r["duty"], r["kind"]
                node = res.setdefault(c, {}).setdefault(d, {})
                if r["status"] == "removed":
                    node.pop(k, None)
                    if not node:
                        res[c].pop(d, None)
                else:
                    node[k] = r["entry"]
                    h = (((mine.get("history") or {}).get(die) or {}).get(c) or {}).get(d)
                    if h is not None:
                        hs.setdefault(c, {})[d] = copy.deepcopy(h)
            if sheet_changed:
                for c, duties in res.items():
                    for d, kinds in (duties or {}).items():
                        for k, e in (kinds or {}).items():
                            if isinstance(e, dict) and (c, d, k) not in touched:
                                e["older_sheet"] = {"since": _tk._now(), "take": take["id"], "reason": "sheet changed"}
                                marked += 1
            if not _dr._write_all(doc):
                raise TakeError("ledger_not_written", "The stored results could not be written.", status=500)

    def _undo():
        with _dr.using_store(_dr.shared_store_path()):
            with _dr._store_write_lock():
                d = _dr.read_all()
                for b, node in old_nodes.items():
                    d.setdefault(b, {})[die] = node
                _dr._write_all(d)
    undo.append(_undo)
    return marked
