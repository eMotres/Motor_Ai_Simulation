"""The strength runs of a project: where a STEP comes from, the set-up, the job and the stored result.

Everything lies in the project's own folder beside its 3-D models::

    structural/runs.json             {"files": [uploads], "runs": [...]}, with the pending audit rows
    structural/files/<file id>       the uploaded STEP files
    structural/geometry/<key>/       a STEP read once: geometry.json, surface.bin (what the page draws), bodies.brep (what is meshed)
    structural/runs/<run id>/        result.json, fields.bin, report.pdf

Every run is a job of the queue on its own (``run_target.NO_MACHINE``: it is about no motor of the catalogue, whatever is loaded).

A run names the STEP it was computed on by its source, revision and SHA-256.  Nothing is recomputed when that file changes: the run is
marked outdated when it is read (``state_of``).

Who sees what: staff see every run; the customer side sees a run that is not marked internal and whose STEP it may see now: the row of the
project model or document, or the full CAD model of the motor (NDA).  A run on an upload carries its own mark only.  Whoever may change the project's documents
may set up and compute; the solve permission of the application (``jobs.require_solve_allowed``) stands on top of that.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from motor_ai_sim import jobs as _J
from motor_ai_sim import run_target
from motor_ai_sim.development import access, documents, project_model3d, store
from motor_ai_sim.development.project_uploads import flush_events, queue_event
from motor_ai_sim.structural import child, faces, orders
from motor_ai_sim.structural import setup as _setup

log = logging.getLogger(__name__)

STORE = "structural/runs.json"
KIND = "structural"
KIND_READ = "structural.read"
RUN_ID = re.compile(r"^str-[0-9a-f]{12}$")
KEY = re.compile(r"^[0-9a-f]{24}$")
SOURCES = ("model3d", "document", "upload", "motor")
STEP_EXT = (".step", ".stp")
LIVE = ("queued", "running")
#: a run is written down a moment before it enters the queue: that long the queue may not know it yet
START_S = 30.0
#: change when a STEP would be read differently: every stored reading is then made again
READER = "1"
KEEP_READINGS = 12
MAX_RUNS = 400
MAX_BYTES = 30 * 1024 * 1024


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _may_compute() -> None:
    """Who starts calculations at all (the rule of every solve of the application), before the rights in the project count."""
    _J.require_solve_allowed()
    _J.require_agreement_at_simulation()


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def folder(project_id: str) -> Path:
    return store.path_for(project_id) / "structural"


class Caller:
    """One signed-in reader of one project: his rights, read once per request."""

    def __init__(self, user: dict, project: dict, role: str | None, authorization: str | None = None):
        self.user, self.project, self.role, self.authorization = user, project, role, authorization
        self.id = str(project.get("id") or "")
        self.staff = access.is_engineer(user)
        self.can_edit = self.staff or role in ("owner", "engineer")
        self.prices = access.sees_prices(user, project)

    def require_edit(self):
        if not self.can_edit:
            raise HTTPException(403, "Project engineer access required")


# ── the store ────────────────────────────────────────────────────────────────────────────────────────────────────

def _doc(project_id: str) -> dict:
    v = store.load_json(project_id, STORE, {})
    return {"files": [r for r in v.get("files") or [] if isinstance(r, dict)], "runs": [r for r in v.get("runs") or [] if isinstance(r, dict)]} if isinstance(v, dict) else {"files": [], "runs": []}


def _change(project_id: str, fn) -> Any:
    out: dict = {}

    def apply(doc: dict) -> None:
        doc.setdefault("files", []); doc.setdefault("runs", [])
        out["value"] = fn(doc)
    store.mutate_json(project_id, STORE, apply, default={"files": [], "runs": []})
    try:
        flush_events(project_id, STORE)
    except Exception as ex:                                 # noqa: BLE001 - the audit row is in the store; the next call writes it
        log.error("structural: audit row left pending (%s)", ex)
    return out.get("value")


def _audit(doc: dict, who: str, action: str, row: dict, extra: dict | None = None) -> None:
    queue_event(doc, who, "structural." + action, "structural", str(row.get("id") or ""), {"name": row.get("name"), **(extra or {})})


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-" + secrets.token_hex(4))
    tmp.write_text(json.dumps(value), encoding="utf-8")
    os.replace(tmp, path)


# ── where a STEP comes from ──────────────────────────────────────────────────────────────────────────────────────

_REV = re.compile(r"(?i)(?:^|[ _\-.])(?:rev|r|v|version|ver)[ _\-.]?[0-9a-z]{1,4}(?=$|[ _\-.])|(?:^|[ _\-.])\d{4}-?\d{2}-?\d{2}(?=$|[ _\-.])")


def stem(name: str) -> str:
    """The file name without its revision, date and extension: two uploads with the same stem are revisions of one part."""
    s = re.sub(r"(?i)\.(step|stp)$", "", str(name or "").strip())
    return re.sub(r"[ _\-.]+", " ", _REV.sub(" ", _REV.sub(" ", s))).strip().lower() or s.lower()


def _listed(c: Caller, kind: str | None = None) -> list[dict]:
    """The STEP files of one kind (or of every kind) that this caller may see now."""
    rows = []
    if kind in (None, "model3d"):
        for r in project_model3d.visible_rows(project_model3d.load_rows(c.id), c.staff):
            rows.append(_source("model3d", r["id"], r.get("name"), r.get("revision"), r.get("sha256"), r.get("size"), r.get("uploaded_at")))
    if kind in (None, "document"):
        for r in documents._visible(store.load_documents(c.id), c.staff, prices=c.prices):
            if str(r.get("name") or "").lower().endswith(STEP_EXT) and not r.get("file_deleted"):
                rows.append(_source("document", r["id"], r.get("name"), r.get("revision"), r.get("sha256"), r.get("size"), r.get("uploaded_at")))
    if kind in (None, "upload"):
        for r in _doc(c.id)["files"]:
            if c.staff or not r.get("internal"):
                rows.append(_source("upload", r["id"], r.get("name"), r.get("revision"), r.get("sha256"), r.get("size"), r.get("uploaded_at")))
    if kind in (None, "motor"):
        rows += _motors(c)
    return rows


def sources(c: Caller) -> list[dict]:
    """Every STEP this caller may compute on, newest first; ``newest`` = no later revision of the same part exists."""
    rows = sorted(_listed(c), key=lambda r: str(r["at"] or ""), reverse=True)
    seen: set = set()
    for r in rows:
        k = (r["kind"], stem(r["name"]) if r["kind"] != "motor" else r["id"])
        r["newest"] = k not in seen
        seen.add(k)
    return rows


def _source(kind, id_, name, revision, sha, size, at) -> dict:
    return {"kind": kind, "id": str(id_), "name": str(name or "part.step"), "revision": str(revision or ""), "sha256": str(sha or ""), "size": size, "at": at}


def _motors(c: Caller) -> list[dict]:
    """The CAD models of the project's motors, for a caller who may have the full STEP."""
    from motor_ai_sim import model3d as M
    ident, rec = project_model3d._identity(c.user)
    if not (c.staff or M.can_download(ident, rec)):
        return []
    out = []
    for l in access.visible_motor_links(c.user, c.project):
        if not isinstance(l, dict) or not l.get("die"):
            continue
        try:
            e = _motor_entry(c, str(l["die"]), str(l.get("config") or ""))
        except HTTPException:
            continue
        s = M.file_row(e, "step")
        if s:
            out.append(_source("motor", "%s/%s" % (e["die"], e["config"]), s["name"], (e["manifest"].get("template") or {}).get("version") or "",
                               s["sha256"], s["bytes"], e["manifest"].get("built_at")))
    return out


def _motor_entry(c: Caller, die: str, config: str) -> dict:
    from motor_ai_sim.routes.model3d import _entry_for
    return _entry_for(c.authorization, die, config)


def find_source(c: Caller, kind: str, id_: str) -> tuple[dict, Path]:
    """The STEP itself, for a caller who may see it; 404 otherwise (never a hint that it exists)."""
    if kind not in SOURCES:
        raise HTTPException(422, "Unknown source of the STEP file")
    path = None
    row = next((r for r in _listed(c, kind) if r["id"] == str(id_)), None)
    if row is None:
        raise HTTPException(404, "STEP file not found")
    if kind == "model3d":
        path = project_model3d._file_path(c.id, row["id"])
    elif kind == "document":
        full = next((r for r in store.load_documents(c.id) if r.get("id") == row["id"]), {})
        path = store.read_document_file(c.id, str(full.get("file_id") or ""))
    elif kind == "upload":
        p = folder(c.id) / "files" / row["id"]
        path = p if store.valid_file_id(row["id"]) and p.is_file() else None
    else:
        from motor_ai_sim import model3d as M
        die, _, config = row["id"].partition("/")
        f = M.file_row(_motor_entry(c, die, config), "step")
        path = f and f["path"]
    if path is None:
        raise HTTPException(404, "STEP file not found")
    if Path(path).stat().st_size > MAX_BYTES:
        raise HTTPException(413, "The STEP file is larger than %d MB" % (MAX_BYTES // 1048576))
    return row, Path(path)


def add_upload(c: Caller, stream, name: str, revision: str = "") -> dict:
    """One STEP put in by hand; it stays with the project."""
    from motor_ai_sim.production import step_glb
    c.require_edit()
    name = re.sub(r"[\x00-\x1f\x7f/\\]+", " ", str(name or "")).strip()[:200] or "part.step"
    if not name.lower().endswith(STEP_EXT):
        raise HTTPException(422, "Choose a STEP file (.step or .stp)")
    file_id = secrets.token_urlsafe(16)
    while not store.valid_file_id(file_id):
        file_id = secrets.token_urlsafe(16)
    store.ensure_writable()
    dest = folder(c.id) / "files" / file_id
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest, size, head = hashlib.sha256(), 0, b""
    try:
        with dest.open("wb") as fh:
            while block := stream.read(1 << 20):
                size += len(block)
                if size > MAX_BYTES:
                    raise HTTPException(413, "The STEP file is larger than %d MB" % (MAX_BYTES // 1048576))
                head = (head + block)[:64]
                digest.update(block)
                fh.write(block)
        if not step_glb.looks_like_step(head):
            raise HTTPException(422, "This file is not a STEP file")
        from motor_ai_sim.private_files import chmod_private
        chmod_private(dest)
        row = {"id": file_id, "name": name, "revision": str(revision or "")[:40], "size": size, "sha256": digest.hexdigest(), "uploaded_at": _now(),
               "uploader_email": _email(c.user), "internal": c.staff}

        def put(doc):
            doc["files"].append(row)
            _audit(doc, _email(c.user), "upload", row, {"sha256": row["sha256"]})
        _change(c.id, put)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return _source("upload", file_id, name, row["revision"], row["sha256"], size, row["uploaded_at"])


# ── reading a STEP ───────────────────────────────────────────────────────────────────────────────────────────────

def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while b := fh.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def reading_key(sha: str, bodies: list[int] | None) -> str:
    return hashlib.sha256(("%s|%s|%s" % (READER, sha, "all" if bodies is None else ",".join(map(str, sorted(set(bodies)))))).encode()).hexdigest()[:24]


def start_reading(c: Caller, kind: str, id_: str, bodies: list[int] | None) -> dict:
    """The STEP as bodies and faces: at once when it was read before, otherwise a short job of the queue."""
    c.require_edit()
    _may_compute()
    if bodies is not None and (not isinstance(bodies, list) or not bodies or not all(isinstance(b, int) and not isinstance(b, bool) and b >= 0 for b in bodies)):
        raise HTTPException(422, "Pick at least one body")
    row, path = find_source(c, kind, id_)
    sha = _sha(path)
    key = reading_key(sha, bodies)
    dest = folder(c.id) / "geometry" / key
    if (dest / "geometry.json").is_file():
        os.utime(dest)
        return {"key": key, "status": "done"}
    _write(dest / "state.json", {"status": "queued", "source": {**row, "sha256": sha}, "bodies": bodies, "run_id": (rid := _J.new_run_id("str")), "at": time.time()})

    def work():
        _read(dest, path, bodies, rid)
    try:
        _J.run_job(KIND_READ, work, run_id=rid, priority=_J.Priority.INTERACTIVE, body={"file": row["name"]}, target=run_target.NO_MACHINE, block=False)
    except _J.JobAccepted:
        pass
    _prune_readings(c.id)
    return {"key": key, "status": "queued"}


def _read(dest: Path, path: Path, bodies, rid: str) -> None:
    st = json.loads((dest / "state.json").read_text(encoding="utf-8"))
    _write(dest / "state.json", {**st, "status": "running"})
    with tempfile.TemporaryDirectory(prefix="structural-") as tmp:
        w = Path(tmp)
        try:
            shutil.copyfile(path, w / "part.step")
            geo = child.call("geometry", w, {"step": str(w / "part.step"), "bodies": bodies}, should_stop=lambda: _J.is_cancelled(rid))["geometry"]
            geo["source"] = st["source"]
            for f in ("surface.bin", "bodies.brep"):
                shutil.move(str(w / f), str(dest / f))
            _write(dest / "geometry.json", geo)
            _write(dest / "state.json", {**st, "status": "done"})
        except child.Stopped:
            _write(dest / "state.json", {**st, "status": "stopped"})
        except child.ChildError as ex:
            _write(dest / "state.json", {**st, "status": "failed", "error": str(ex), "list": _body_list(w, bodies)})
        except Exception:                                   # noqa: BLE001
            log.exception("structural: reading a STEP failed")
            _write(dest / "state.json", {**st, "status": "failed", "error": "Reading the STEP failed"})


def _body_list(w: Path, bodies) -> list | None:
    """The names of the bodies when the file as a whole was too much: the page then offers them to pick from."""
    if bodies is not None:
        return None
    try:
        return child.call("geometry", w, {"step": str(w / "part.step"), "list_only": True})["bodies"]
    except Exception:                                       # noqa: BLE001 - then there is only the message
        return None


def _reading(c: Caller, key: str) -> Path:
    if not KEY.match(str(key or "")):
        raise HTTPException(404, "Geometry not found")
    d = folder(c.id) / "geometry" / key
    try:
        src = json.loads((d / "state.json").read_text(encoding="utf-8"))["source"]
    except (OSError, ValueError, KeyError):
        raise HTTPException(404, "Geometry not found")
    if not _sees_source(c, src) and not any(r.get("geometry") == key for r in visible_runs(c)):
        raise HTTPException(404, "Geometry not found")
    return d


def reading(c: Caller, key: str) -> dict:
    d = _reading(c, key)
    st: dict = {}
    for _ in range(2):                                      # it may end between these looks: what is not waiting or running is looked at twice
        if (d / "geometry.json").is_file():
            return {"key": key, "status": "done", "geometry": json.loads((d / "geometry.json").read_text(encoding="utf-8"))}
        st = json.loads((d / "state.json").read_text(encoding="utf-8"))
        if st.get("status") in LIVE and _queue_state(str(st.get("run_id")), st["status"], float(st.get("at") or 0)) in LIVE:
            return {"key": key, "status": st["status"], "error": None, "list": None}
    if st.get("status") in LIVE:                            # the worker was restarted in between
        st.update(status="failed", error="The reading was interrupted. Open the file again")
    return {"key": key, "status": st.get("status"), "error": st.get("error"), "list": st.get("list")}


def surface_path(c: Caller, key: str) -> tuple[Path, dict]:
    p = _reading(c, key) / "surface.bin"
    if not p.is_file():
        raise HTTPException(404, "Geometry not found")
    return p, json.loads((p.parent / "state.json").read_text(encoding="utf-8"))["source"]


def _prune_readings(project_id: str) -> None:
    """Readings can be made again from the STEP: only the newest ones and those the current runs were computed on stay."""
    base = folder(project_id) / "geometry"
    used = {r.get("geometry") for r in _doc(project_id)["runs"] if not r.get("archived")}
    try:
        dirs = sorted((d for d in base.iterdir() if d.is_dir() and KEY.match(d.name)), key=lambda d: d.stat().st_mtime, reverse=True)
    except OSError:
        return
    for d in dirs[KEEP_READINGS:]:
        if d.name not in used:
            shutil.rmtree(d, ignore_errors=True)


# ── the runs ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _sees_source(c: Caller, src: dict) -> bool:
    return c.staff or any(r["kind"] == src.get("kind") and r["id"] == str(src.get("id")) for r in _listed(c, src.get("kind")))


def visible_runs(c: Caller, archived: bool = False) -> list[dict]:
    rows = [r for r in _doc(c.id)["runs"] if (archived and c.staff) or not r.get("archived")]
    if not c.staff:
        rows = [r for r in rows if not r.get("internal") and (r["source"].get("kind") == "upload" or _sees_source(c, r["source"]))]
    return sorted(rows, key=lambda r: str(r.get("created_at") or ""), reverse=True)


def _run(c: Caller, run_id: str) -> dict:
    row = next((r for r in visible_runs(c, archived=True) if r.get("id") == run_id), None) if RUN_ID.match(str(run_id or "")) else None
    if row is None:
        raise HTTPException(404, "Run not found")
    return row


def _queue_state(run_id: str, status: str, written: float) -> str | None:
    """What the queue says of a run that was written down as ``status`` at the time ``written``; None = it knows no such run."""
    rec = _J.queue().status(run_id)
    if rec is None:
        return "queued" if status == "queued" and 0 <= time.time() - written < START_S else None
    return str(rec.state)


def _written(row: dict) -> float:
    try:
        return datetime.datetime.fromisoformat(str(row.get("created_at"))).timestamp()
    except ValueError:
        return 0.0


def _current(project_id: str, row: dict) -> tuple[dict, str]:
    """The row and the state a reader is shown.  A run writes its end into the row first and leaves the queue after that, so a row that still says
    "running" beside a queue that does not was read too early: it is read once more.  "interrupted" is a run that left the queue without an end."""
    if row.get("status") not in LIVE:
        return row, str(row.get("status") or "")
    state = _queue_state(row["id"], row["status"], _written(row))
    if state in LIVE:
        return row, str(state)
    row = next((r for r in _doc(project_id)["runs"] if r.get("id") == row["id"]), row)
    if row.get("status") not in LIVE:
        return row, str(row.get("status") or "")
    return row, {"cancelled": "stopped", "failed": "failed"}.get(str(state), "interrupted")


def state_of(row: dict, now: list[dict]) -> dict:
    """Is the run still about the part of today?  ``now`` = ``sources()``.  ``why`` = "gone" | "changed" | "newer", ``revision`` and ``current`` = the file
    to take instead, when there is one."""
    src = row["source"]
    same = next((s for s in now if s["kind"] == src["kind"] and s["id"] == src["id"]), None)
    part = [] if src["kind"] == "motor" else [s for s in now if s["kind"] == src["kind"] and stem(s["name"]) == stem(src["name"]) and s["sha256"] != src["sha256"]]
    later = [s for s in part if str(s["at"] or "") > str(src.get("at") or "")]
    why, take = None, None
    if same is not None and same["sha256"] and same["sha256"] != src["sha256"]:
        why, take = "changed", same
    elif later:
        why, take = "newer", later[0]
    elif same is None:
        why = "gone"
    return {"outdated": why is not None, "why": why, "revision": take and (take["revision"] or take["name"]), "current": take and {k: take[k] for k in ("kind", "id", "name", "revision")}}


def public(c: Caller, row: dict, now: list[dict]) -> dict:
    row, status = _current(c.id, row)
    out = {k: row.get(k) for k in ("id", "name", "source", "geometry", "created_at", "finished_at", "summary", "error", "phase", "archived")}
    out["status"] = status
    if out["status"] == "interrupted":
        out["error"] = "The calculation was interrupted by an update of the server. Start it again"
    rec = _J.queue().status(row["id"]) if out["status"] == "queued" else None
    out["position"] = rec.position if rec else None
    out.update(state_of(row, now))
    if c.staff:
        out.update(internal=bool(row.get("internal")), author=row.get("author"))
    return out


def list_runs(c: Caller, archived: bool = False) -> dict:
    now = sources(c)
    return {"runs": [public(c, r, now) for r in visible_runs(c, archived)], "can_edit": c.can_edit, "staff": c.staff}


def get_run(c: Caller, run_id: str) -> dict:
    row = _run(c, run_id)
    out = public(c, row, sources(c))
    out["setup"], out["signatures"] = row.get("setup"), row.get("signatures")
    p = folder(c.id) / "runs" / run_id / "result.json"
    if out["status"] == "done" and p.is_file():
        out["result"] = json.loads(p.read_text(encoding="utf-8"))
        out["pdf"] = _pdf_is_current(row, out["result"]) and p.with_name("report.pdf").is_file()
        if fresh := _table(row, out["result"]):
            out["result"]["orders"] = fresh
    return out


def _stamp(excitation: dict | None) -> str:
    """The orders and speeds a PDF was made for, in one short word."""
    return hashlib.sha256(json.dumps(excitation, sort_keys=True).encode()).hexdigest()[:16]


def _table(row: dict, result: dict) -> dict | None:
    """The table of the engine orders worked out from the stored modes by the rules of today, whatever rules the stored one was made by; without
    modes, or from a damaged result, a table that says so.  None = a run without an engine or drive."""
    excitation = (row.get("setup") or {}).get("excitation")
    return orders.from_result(result, excitation) if excitation else None


def _pdf_is_current(row: dict, result: dict) -> bool:
    """False while the PDF of changed orders is not made (``pdf_of`` is written with every change; a run that was never changed has none), and
    when the stored table, which the PDF shows, is not the one the page shows or has no modes behind it."""
    if "pdf_of" in row and row["pdf_of"] != _stamp((row.get("setup") or {}).get("excitation")):
        return False
    fresh = _table(row, result)
    return fresh is None or (orders.has_modes(result) and result.get("orders") == fresh)


def run_file(c: Caller, run_id: str, name: str) -> tuple[Path, dict]:
    row = _run(c, run_id)
    p = folder(c.id) / "runs" / run_id / name
    if name == "report.pdf" and p.is_file() and not _pdf_is_current(row, json.loads(p.with_name("result.json").read_text(encoding="utf-8"))):
        raise HTTPException(404, "There is no PDF for the present engine orders. Press Apply once more to make it")
    if not p.is_file():
        raise HTTPException(404, "File not found")
    return p, row


def start_run(c: Caller, key: str, raw: dict, name: str = "", internal: bool | None = None) -> dict:
    """Check the set-up and put the run into the queue."""
    c.require_edit()
    _may_compute()
    d = _reading(c, key)
    try:
        geo = json.loads((d / "geometry.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(409, "The STEP file is not read yet")
    try:
        st = _setup.clean(raw, geo)
    except _setup.SetupError as ex:
        raise HTTPException(422, str(ex))
    if len(_doc(c.id)["runs"]) >= MAX_RUNS:
        raise HTTPException(409, "This project has %d strength runs. Archive old ones with an engineer first" % MAX_RUNS)
    rid = _J.new_run_id("str")
    row = {"id": rid, "name": re.sub(r"[\x00-\x1f\x7f]+", " ", str(name or "")).strip()[:120] or Path(geo["source"]["name"]).stem, "source": geo["source"],
           "geometry": key, "setup": st, "signatures": _signatures(st, geo), "author": _email(c.user), "created_at": _now(), "status": "queued", "phase": None,
           "summary": None, "internal": c.staff if internal is None or not c.staff else bool(internal), "archived": False}

    def put(doc):
        doc["runs"].append(row)
        _audit(doc, _email(c.user), "run", row, {"file": geo["source"]["name"], "sha256": geo["source"]["sha256"]})
    _change(c.id, put)
    pid = c.id
    try:
        _J.run_job(KIND, lambda: _work(pid, rid, d, geo, st), run_id=rid, body={"project": pid, "part": row["name"]}, target=run_target.NO_MACHINE, block=False)
    except _J.JobAccepted:
        pass
    except BaseException:
        _change(pid, lambda doc: doc["runs"].remove(next(r for r in doc["runs"] if r["id"] == rid)))
        raise
    return {"id": rid, "status": "queued"}


def _signatures(st: dict, geo: dict) -> dict:
    """Every picked face by what it is, so that the set-up can be put on the next revision of the part."""
    ids = {i for part in ("supports", "loads", "masses") for r in st[part] for i in r.get("faces", [])}
    return {str(i): faces.signature(geo, i) for i in sorted(ids)}


def _patch(pid: str, rid: str, **kw) -> None:
    def put(doc):
        for r in doc["runs"]:
            if r["id"] == rid:
                r.update(kw)
    store.mutate_json(pid, STORE, put, default={"files": [], "runs": []})


def _work(pid: str, rid: str, reading_dir: Path, geo: dict, st: dict) -> None:
    stop = lambda: _J.is_cancelled(rid)
    t0 = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="structural-") as tmp:
            w = Path(tmp)
            shutil.copyfile(reading_dir / "bodies.brep", w / "bodies.brep")
            _patch(pid, rid, status="running", phase="mesh")
            meshes = child.call("mesh", w, {"geometry": geo, "setup": st}, should_stop=stop)["meshes"]
            _patch(pid, rid, phase="solve")
            result = child.call("solve", w, {"geometry": geo, "setup": st}, should_stop=stop)["result"]
            result["meshes"], result["seconds"] = meshes, round(time.time() - t0, 1)
            _patch(pid, rid, phase="report")
            row = next(r for r in _doc(pid)["runs"] if r["id"] == rid)
            project = store.get_project(pid) or {}
            try:
                child.call("report", w, {"result": result, "setup": st, "geometry": geo, "name": row["name"], "source": geo["source"],
                                         "created_at": row["created_at"], "run": rid, "project": str(project.get("title") or project.get("name") or pid)}, should_stop=stop)
            except child.ChildError as ex:                  # the numbers are there: a run is not lost for its paper
                log.error("structural: %s without a PDF: %s", rid, ex)
            dest = folder(pid) / "runs" / rid
            dest.mkdir(parents=True, exist_ok=True)
            for f in ("fields.bin", "report.pdf"):
                if (w / f).is_file():
                    shutil.move(str(w / f), str(dest / f))
            _write(dest / "result.json", result)
        _patch(pid, rid, status="done", phase=None, finished_at=_now(), summary=summary(result))
    except child.Stopped:
        _patch(pid, rid, status="stopped", phase=None, finished_at=_now())
    except child.ChildError as ex:
        _patch(pid, rid, status="failed", phase=None, finished_at=_now(), error=str(ex))
    except Exception:                                       # noqa: BLE001
        log.exception("structural: run %s failed", rid)
        _patch(pid, rid, status="failed", phase=None, finished_at=_now(), error="The calculation failed")


def summary(result: dict) -> dict:
    """The few numbers of the list."""
    f = result["fine"]
    safe = [c["safety"] for c in f["cases"] if c.get("safety") is not None]
    return {"hz": f["modes"][0]["hz"] if f["modes"] else None, "upper_bound": bool(result["upper_bound"] or result.get("bonded")), "safety": min(safe) if safe else None,
            "stress": max((c["stress"] for c in f["cases"] if c["stress"] is not None), default=None), "peak": max((c["peak"] for c in f["cases"]), default=None),
            "u": max((c["u"] for c in f["cases"]), default=None), "kg": result["mass"]["kg"], "marks": sum(bool(r["mark"]) for r in result["two_meshes"] if r["what"] != "peak"),
            "edge": any(c.get("edge") for c in f["cases"]), "rules": 1 if result.get("schema") == "structural-result-1" else 2}


def stop_run(c: Caller, run_id: str) -> dict:
    row = _run(c, run_id)
    c.require_edit()
    row, status = _current(c.id, row)
    if status not in LIVE:
        return {"id": run_id, "status": status}
    try:
        _J.cancel_run(run_id, is_admin=True if c.staff else None)
    except _J.NotOwner:
        raise HTTPException(403, "Only the person who started the run may stop it")
    row, status = _current(c.id, row)
    if status == "stopped" and row.get("status") in LIVE:
        _patch(c.id, run_id, status="stopped", phase=None, finished_at=_now())
    return {"id": run_id, "status": "stopping"}


def patch_run(c: Caller, run_id: str, body: dict) -> dict:
    """``name``, ``archived``, ``excitation`` (a finished run with modes: the table of speeds is made anew from the stored modes, no new
    calculation); staff also ``internal``.  Nothing is deleted."""
    row = _run(c, run_id)
    c.require_edit()
    unknown = set(body) - {"name", "archived", "internal", "excitation"}
    if unknown or not body:
        raise HTTPException(422, "Send name, archived, internal or excitation")
    if "internal" in body and not c.staff:
        raise HTTPException(403, "Only MOTRES staff change who sees a run")
    if any(k in body and not isinstance(body[k], bool) for k in ("archived", "internal")):
        raise HTTPException(422, "archived and internal are true or false")
    excitation, result = _new_excitation(c, row, body["excitation"]) if "excitation" in body else (None, None)
    dest = folder(c.id) / "runs" / run_id

    def put(doc):
        for r in doc["runs"]:
            if r["id"] == run_id:
                if "name" in body:
                    r["name"] = re.sub(r"[\x00-\x1f\x7f]+", " ", str(body["name"] or "")).strip()[:120] or r["name"]
                for k in ("archived", "internal"):
                    if k in body:
                        r[k] = body[k]
                if excitation is not None:
                    # the PDF of the old orders goes first; the table and the orders change together, so two changes at once cannot mix
                    r["pdf_of"] = None
                    (dest / "report.pdf").unlink(missing_ok=True)
                    _write(dest / "result.json", result)
                    r["setup"] = {**r["setup"], "excitation": excitation}
                _audit(doc, _email(c.user), "change", r, {k: body[k] for k in body})
    _change(c.id, put)
    if excitation is not None:
        _remake_pdf(c, run_id)
    return public(c, _run(c, run_id), sources(c)) if c.staff or not body.get("archived") else {"id": run_id, "archived": True}


def _new_excitation(c: Caller, row: dict, raw) -> tuple[dict, dict]:
    """The excitation checked, and the result of the run with the table made anew from its stored modes.  409 when there is nothing to make it from."""
    row, status = _current(c.id, row)
    if status != "done":
        raise HTTPException(409, "The run is not finished: change the engine or drive when it is done")
    p = folder(c.id) / "runs" / row["id"] / "result.json"
    try:
        result = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(409, "The run has no result")
    if not orders.has_modes(result):
        raise HTTPException(409, "The run has no natural modes: compute it again with at least one mode")
    try:
        excitation = orders.clean(raw)
    except _setup.SetupError as ex:
        raise HTTPException(422, str(ex))
    if excitation is None:
        raise HTTPException(422, "Send the engine or drive: orders, speeds and margin")
    result["orders"] = orders.from_result(result, excitation)
    return excitation, result


def _remake_pdf(c: Caller, run_id: str) -> None:
    """The one-page report made anew with the new table.  It needs the reading of the STEP.  When that is gone or anything fails the run has no
    PDF (the old one is gone already) and the page says so; a report that is overtaken by a newer change is thrown away."""
    row = _run(c, run_id)
    dest = folder(c.id) / "runs" / run_id
    made, ready = _stamp(row["setup"].get("excitation")), dest / ("report.pdf.tmp-" + secrets.token_hex(4))
    try:
        geo = json.loads((folder(c.id) / "geometry" / row["geometry"] / "geometry.json").read_text(encoding="utf-8"))
        result = json.loads((dest / "result.json").read_text(encoding="utf-8"))
        result["orders"] = orders.from_result(result, row["setup"]["excitation"])       # of these orders, whatever was written since
        project = store.get_project(c.id) or {}
        with tempfile.TemporaryDirectory(prefix="structural-") as tmp:
            w = Path(tmp)
            shutil.copyfile(dest / "fields.bin", w / "fields.bin")
            child.call("report", w, {"result": result, "setup": row["setup"], "geometry": geo, "name": row["name"], "source": geo["source"],
                                     "created_at": row["created_at"], "run": run_id, "project": str(project.get("title") or project.get("name") or c.id)})
            shutil.move(str(w / "report.pdf"), str(ready))

        def put(doc):
            for r in doc["runs"]:
                if r["id"] == run_id and _stamp(r["setup"].get("excitation")) == made and ready.is_file():
                    os.replace(ready, dest / "report.pdf")
                    r["pdf_of"] = made
        store.mutate_json(c.id, STORE, put, default={"files": [], "runs": []})
    except Exception as ex:                                 # noqa: BLE001 - the numbers are stored: a report is not worth a failed change
        log.error("structural: %s has no PDF for its present orders: %s", run_id, ex)
    finally:
        ready.unlink(missing_ok=True)


def match(c: Caller, run_id: str, key: str) -> dict:
    """The set-up of a run on another reading (the next revision): which face is which now."""
    row = _run(c, run_id)
    d = _reading(c, key)
    try:
        geo = json.loads((d / "geometry.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(409, "The STEP file is not read yet")
    sig = row.get("signatures") or {}
    ids = sorted(sig, key=int)
    names = [b["name"] for b in geo["bodies"]]
    old = [b["name"] for b in json.loads((folder(c.id) / "geometry" / row["geometry"] / "geometry.json").read_text(encoding="utf-8"))["bodies"]] \
        if (folder(c.id) / "geometry" / row["geometry"] / "geometry.json").is_file() else []
    return {"faces": dict(zip(ids, faces.match([sig[i] for i in ids], geo))), "bodies": [names.index(n) if n in names else None for n in old]}
