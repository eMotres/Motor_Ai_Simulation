"""The laser nesting of an order (owner 2026-11-30): copper plates and FR4 insulation of an order are nested on a
sheet per MATERIAL + THICKNESS, and the result - a DXF (layers CUT, SHEET), a PNG preview and a line in the Excel - goes into the package ZIP.

The geometry and the algorithm are in ``nesting.py``.  This module decides WHAT is nested and runs it in the background:
* only copper plates and FR4 insulation are nested (laminations are not laser cut; their DXF goes into the ZIP as it is);
* the groups come from the part fields (``material``, ``thickness_mm``) and the one DXF of each part - never from names.  A flat part with no
  thickness, no material, no DXF or several DXFs is listed as BLOCKED with its name and why; a group that has a blocked part (same material) is held
  back, the other groups and the rest of the package are produced;
* the quantities are the order's totals (motors x per motor + spares, as edited); the sheet width per group (default 500 mm), the gap (1 mm) and the
  mirror switch (on) are settings of the order;
* the work never runs in the request: one worker thread starts a child process (``python -m motor_ai_sim.production.nesting``) at low priority with a
  time limit; the order shows ``queued / running / ready / failed / blocked``; a result is cached by the hash of the shapes, quantities, widths, gap and
  mirror switch, so an unchanged order is ready at once.  Nothing needs the network."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from motor_ai_sim.production import categories, models, nesting as N, store

log = logging.getLogger(__name__)

STATUS_FILE = "order_nesting.json"
TIME_LIMIT_S = 540
STALE_AFTER_S = 1200
DEFAULT_SETTINGS = {"default_width_mm": N.DEFAULT_WIDTH, "sheet_width_mm": {}, "gap_mm": N.DEFAULT_GAP, "mirror": True}

_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="nesting")
_lock = threading.Lock()
#: tests (and a deployment without a worker thread) can run the job in the caller
RUN_INLINE = False


class SettingsError(ValueError):
    pass


def normalize_settings(raw: Any, current: Optional[dict] = None) -> dict:
    """The nesting settings of an order, validated: widths 50 - 3000 mm, gap 0.2 - 20 mm, two switches."""
    out = {**DEFAULT_SETTINGS, "sheet_width_mm": dict(DEFAULT_SETTINGS["sheet_width_mm"]), **(current or {})}
    raw = raw if isinstance(raw, dict) else {}

    def num(v: Any, low: float, high: float, what: str) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
            raise SettingsError("%s must be a number from %g to %g mm." % (what, low, high))
        return float(v)
    if "default_width_mm" in raw:
        out["default_width_mm"] = num(raw["default_width_mm"], 50, 3000, "The sheet width")
    if "sheet_width_mm" in raw:
        if not isinstance(raw["sheet_width_mm"], dict):
            raise SettingsError("sheet_width_mm is a map of group to width.")
        out["sheet_width_mm"] = {str(k)[:120]: num(v, 50, 3000, "The sheet width") for k, v in raw["sheet_width_mm"].items()}
    if "gap_mm" in raw:
        out["gap_mm"] = num(raw["gap_mm"], 0.2, 20, "The gap")
    if "mirror" in raw:
        if not isinstance(raw["mirror"], bool):
            raise SettingsError("mirror is true or false.")
        out["mirror"] = raw["mirror"]
    return out


def settings_of(order: dict) -> dict:
    return normalize_settings({}, order.get("nesting_settings") or {})


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _material(part: dict) -> str:
    m = part.get("material_i18n") if isinstance(part.get("material_i18n"), dict) else {}
    return str(m.get("en") or m.get("zh") or part.get("material") or "").strip()


def plan(die: str, config: str, order: dict, settings: dict) -> dict:
    """What is nested and what blocks: ``{"groups": [{key, material, thickness_mm, parts: [{part_id, name, dxf, dxf_sha256, qty}]}], "held": [{key,
    reasons}], "blocked": [{part_id, name, code, message}]}``.  The DXF is the one recorded on the order line (its hash is checked)."""
    parts = {str(p.get("id")): p for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)}
    groups: dict[str, dict] = {}
    blocked: list[dict] = []
    for ln in order.get("lines", []):
        cat = ln.get("category")
        if not categories.is_laser(cat):
            continue
        part = parts.get(ln["part_id"]) or {}
        name = (ln.get("name") or {}).get("en") or (ln.get("name") or {}).get("zh") or ln["part_id"]

        def block(code: str, why: str):
            blocked.append({"part_id": ln["part_id"], "name": name, "material": _norm(_material(part)), "code": code, "message": "%s: %s" % (name, why)})
        material, thickness = _material(part), part.get("thickness_mm")
        files = [f for f in (ln.get("files") or {}).get("dxf", [])]
        if not material:
            block("no_material", "the part has no material")
        elif not isinstance(thickness, (int, float)) or thickness <= 0:
            block("no_thickness", "the part has no thickness (mm)")
        elif len(files) != 1:
            block("no_dxf" if not files else "several_dxf", "no DXF is attached to the part" if not files else "%d current DXFs are attached; keep one" % len(files))
        else:
            path = store.read_uploaded_file(die, config, files[0]["file_id"])
            if path is None or N.sha256_of(path) != files[0]["sha256"]:
                block("dxf_changed", "its DXF changed or is gone since the order was made")
                continue
            key = "%s|%g" % (_norm(material), thickness)
            g = groups.setdefault(key, {"key": key, "material": material, "thickness_mm": float(thickness), "parts": []})
            g["parts"].append({"part_id": ln["part_id"], "name": name, "dxf": str(path), "dxf_sha256": files[0]["sha256"], "qty": int(ln["qty"])})
    held = []
    everything = any(not b["material"] for b in blocked)                 # a part with no material could belong to any group
    for key in list(groups):
        why = [b["message"] for b in blocked if everything or b["material"] == key.split("|")[0]]
        if why:
            held.append({"key": key, "material": groups[key]["material"], "thickness_mm": groups[key]["thickness_mm"], "reasons": why})
            del groups[key]
    return {"groups": sorted(groups.values(), key=lambda g: g["key"]), "held": held, "blocked": blocked}


def _code_version() -> str:
    """A hash of the nesting module's own source: a cached result never outlives the code that made it (owner / coordinator 2026-11-30: after the reader fix
    the first order still answered the OLD failure).  Every change of ``nesting.py`` - reader, packer, checks - is a new key."""
    try:
        return hashlib.sha256(Path(N.__file__).read_bytes()).hexdigest()[:16]
    except OSError:
        return "unknown-%s" % N.ALGORITHM


_CODE_VERSION = _code_version()


def cache_key(groups: list[dict], settings: dict) -> str:
    body = {"algo": N.ALGORITHM, "code": _CODE_VERSION, "gap": settings["gap_mm"], "mirror": settings["mirror"], "chord": N.CHORD_TOL,
            "groups": [{"key": g["key"], "width": float(settings["sheet_width_mm"].get(g["key"], settings["default_width_mm"])),
                        "parts": sorted((p["part_id"], p["dxf_sha256"], p["qty"]) for p in g["parts"])} for g in groups]}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def _dir(die: str, config: str, key: str) -> Path:
    return store.path_for(die, config) / "nesting" / key[:32]


def status(die: str, config: str, order_id: str) -> Optional[dict]:
    """The nesting status of an order, or None when it has none.  A queued / running job that has been silent for too long is failed (the worker died)."""
    import datetime
    rec = ((store.load_file(die, config, STATUS_FILE) or {}).get("orders") or {}).get(order_id)
    if not rec:
        return None
    if rec.get("status") in ("queued", "running"):
        try:
            age = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.strptime(rec["queued_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)).total_seconds()
        except (KeyError, ValueError):
            age = 0
        if age > STALE_AFTER_S:
            rec = {**rec, "status": "failed", "error": {"code": "worker_lost", "message": "The nesting worker did not finish."}}
    return rec


def _put(die: str, config: str, order_id: str, rec: Optional[dict], of_job: Optional[str] = None) -> None:
    """``of_job``: written only while the order still waits for the job of that key; a result that comes after the order changed is dropped."""
    def mut(d):
        orders = d.setdefault("orders", {})
        if of_job is not None and (orders.get(order_id) or {}).get("key") != of_job:
            return
        if rec is None:
            orders.pop(order_id, None)
        else:
            orders[order_id] = rec
    store.mutate_file(die, config, STATUS_FILE, mut)


def outdated(die: str, config: str, order: dict) -> bool:
    """The stored nesting is not the one of these lines: a quantity, a DXF, a material, a thickness or a setting changed since (or none was made yet)."""
    rec, settings = status(die, config, order["id"]), settings_of(order)
    pl = plan(die, config, order, settings)
    if not pl["groups"] and not pl["held"] and not pl["blocked"]:
        return rec is not None
    if rec is None:
        return True
    return (rec.get("key"), rec.get("held"), rec.get("blocked")) != (cache_key(pl["groups"], settings) if pl["groups"] else None, pl["held"], pl["blocked"])


def schedule(die: str, config: str, order_id: str, force: bool = False) -> Optional[dict]:
    """Plan the nesting of an order and start it (or take the cached result).  Returns the status record; None when the order has no laser parts."""
    from motor_ai_sim.production import order as O
    order = O.get_order(die, config, order_id)
    if order is None or order.get("status") == "cancelled":
        return None
    settings = settings_of(order)
    pl = plan(die, config, order, settings)
    if not pl["groups"] and not pl["held"] and not pl["blocked"]:
        _put(die, config, order_id, None)
        return None
    now = models._now()
    base = {"settings": settings, "held": pl["held"], "blocked": pl["blocked"], "queued_at": now, "groups": [], "failed": [], "error": None}
    if not pl["groups"]:
        rec = {**base, "status": "blocked", "key": None}
        _put(die, config, order_id, rec)
        return rec
    key = cache_key(pl["groups"], settings)
    done = _dir(die, config, key) / "result.json"
    cached = json.loads(done.read_text(encoding="utf-8")) if done.is_file() and not force else None
    if cached is not None and cached.get("groups") and not cached.get("failed"):       # a FAILED group is never served from the cache: it is tried again
        rec = {**base, "status": "ready" if cached["groups"] else "failed", "key": key, "groups": cached["groups"], "failed": cached.get("failed", []),
               "error": cached.get("error"), "finished_at": now}
        _put(die, config, order_id, rec)
        return rec
    rec = {**base, "status": "queued", "key": key}
    _put(die, config, order_id, rec)
    if RUN_INLINE:
        _run(die, config, order_id, key, pl["groups"], settings, rec)
    else:
        _executor.submit(_run, die, config, order_id, key, pl["groups"], settings, rec)
    return status(die, config, order_id)


def _run(die: str, config: str, order_id: str, key: str, groups: list[dict], settings: dict, rec: dict) -> None:
    out = _dir(die, config, key)
    try:
        _put(die, config, order_id, {**rec, "status": "running", "started_at": models._now()}, key)
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="nesting_") as tmp:
            job = Path(tmp) / "job.json"
            job.write_text(json.dumps({"settings": settings, "groups": groups, "time_limit_s": TIME_LIMIT_S}), encoding="utf-8")
            cmd = [sys.executable, "-m", "motor_ai_sim.production.nesting", str(job), str(out)]
            kwargs: dict = {} if os.name == "nt" else {"preexec_fn": lambda: os.nice(10)}
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=TIME_LIMIT_S + 60, **kwargs)
            except subprocess.TimeoutExpired:
                raise N.NestError("timeout", "The nesting ran out of time.")
            try:
                result = json.loads((p.stdout or "").strip().splitlines()[-1])
            except (ValueError, IndexError):
                log.warning("production nesting: no result (rc=%s): %s", p.returncode, (p.stderr or "")[-300:])
                raise N.NestError("worker_failed", "The nesting worker failed.")
        ok = bool(result.get("groups"))
        if ok and not result.get("failed"):                       # only a complete success is cached; a failure is retried at the next schedule
            (out / "result.json").write_text(json.dumps(result), encoding="utf-8")
        else:
            (out / "result.json").unlink(missing_ok=True)
        _put(die, config, order_id, {**rec, "status": "ready" if ok else "failed", "groups": result.get("groups", []), "failed": result.get("failed", []),
                                     "error": result.get("error"), "finished_at": models._now()}, key)
    except N.NestError as exc:
        _put(die, config, order_id, {**rec, "status": "failed", "error": {"code": exc.code, "message": str(exc)}, "finished_at": models._now()}, key)
    except Exception as exc:                                              # noqa: BLE001 - a worker never crashes the API; the order shows a failed status
        log.warning("production nesting failed (%s)", type(exc).__name__)
        _put(die, config, order_id, {**rec, "status": "failed", "error": {"code": "worker_failed", "message": "The nesting worker failed."}, "finished_at": models._now()}, key)


def preview_png(die: str, config: str, order_id: str, index: int) -> Optional[Path]:
    """The preview PNG of the ``index``-th group of a READY nesting (hash-checked), or None."""
    rec = status(die, config, order_id)
    if not rec or rec.get("status") != "ready" or not (0 <= index < len(rec.get("groups") or [])):
        return None
    f = rec["groups"][index]["files"]["png"]
    path = _dir(die, config, rec["key"]) / f["name"]
    return path if path.is_file() and N.sha256_of(path) == f["sha256"] else None


def package_entries(die: str, config: str, order: dict) -> list[dict]:
    """The nesting files of a READY nesting for the ZIP: DXF and PNG per group, hash-checked; none when it is not ready.  ``file_id`` is a
    synthetic id for the download log."""
    rec = order["nesting_record"] if "nesting_record" in order else status(die, config, order["id"])          # an earlier file set carries its own (order_files.as_set)
    if not rec or rec.get("status") != "ready":
        return []
    base = _dir(die, config, rec["key"])
    out = []
    for g in rec["groups"]:
        for kind in ("dxf", "png"):
            f = g["files"][kind]
            path = base / f["name"]
            if not path.is_file() or N.sha256_of(path) != f["sha256"]:
                continue
            out.append({"arcname": "nesting/" + f["name"], "path": path, "file_id": "nesting-%s-%s" % (rec["key"][:12], f["name"]), "name": f["name"], "sha256": f["sha256"],
                        "part_id": None})
    return out
