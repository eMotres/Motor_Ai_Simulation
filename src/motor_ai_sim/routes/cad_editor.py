"""Storage of the 3-D models behind the embedded SolidCraft editor: one model per motor, every save a new version.

A model folder holds ``model.json`` and the versions ``v0001.sc``, ``v0002.sc`` ...  The first one is the imported file; a version saved later
is the design as JSON text.  Next to each stands ``v0002.meta.json``: author, time, note, the version it was based on and its format.
Nothing is ever deleted: returning to an older version stores its content as the newest one.

The page is for administrators.  MOTRES agent accounts may list, read and store versions (``cad_agent`` below, the same list in the role
gate of ``auth``); the editor's ticket and the catalogue values stay with the administrators.

The STEP and the 3-D view of a version are made by a worker of its own (``cad.solidcraft_queue``) in the folder ``files`` beside
``models``; here they are only read, by administrators.  One model may serve several configurations of a motor (``configs`` in
``model.json``): then the files are asked for with ``?config=``.

The same worker packs the newest version with its finished bodies (``open.sc``), so the editor need not build every step again.  A ticket asked
for with ``packed`` holds that copy when it was made of exactly the stored design by the program of the editor; the stored version stays the
only original."""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import math
import os
import re
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from motor_ai_sim import auth
from motor_ai_sim import json_store
from motor_ai_sim.auth import require_admin
from motor_ai_sim.cad import solidcraft_queue
from motor_ai_sim.cad import profile_lock
from motor_ai_sim.safe_paths import request_path
from motor_ai_sim.cad.solidcraft import PINNED_VERSION
from motor_ai_sim.workspace import shared_root


class PackedFileResponse(FileResponse):
    """Use larger ASGI reads for a verified packed ticket's large file."""

    chunk_size = 1024 * 1024

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/cad-editor", tags=["cad-editor"])
MAX_DESIGN = 16 * 1024 * 1024
MAX_NOTE = 200
MAX_SESSION = 60
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_NAME = re.compile(r"^v\d{4}\.sc$")
_OPEN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.sc$")
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def admin_or_agent(authorization: str | None = Header(default=None)) -> dict:
    """An administrator, or a MOTRES agent account with the engineer role (``agent: True`` in the answer)."""
    is_admin, user = auth._is_admin_caller(authorization)
    if not is_admin and auth.cad_model_agent(user):
        return {**user, "agent": True}
    return require_admin(authorization)


def _models() -> Path:
    return Path(str(shared_root())) / "cad_editor" / "models"


def _safe(value: str) -> str:
    if not _ID.fullmatch(value or "") or value in (".", ".."):
        raise HTTPException(404, "model not found")
    return value


def _model(mid: str) -> tuple[Path, dict[str, Any]]:
    p = _models() / _safe(mid)
    if not p.is_dir() or not p.resolve().is_relative_to(_models().resolve()):
        raise HTTPException(404, "model not found")
    if not (p / "model.json").resolve().is_relative_to(p.resolve()):
        raise HTTPException(404, "model not found")
    try:
        data = json.loads((p / "model.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "model not found")
    if (not isinstance(data, dict) or data.get("id") != mid
            or not isinstance(data.get("title"), str) or not data["title"]
            or ("config" in data and (not isinstance(data.get("config"), str) or not data["config"]))
            or ("die" in data and (not isinstance(data.get("die"), str) or not data["die"]))):
        raise HTTPException(404, "model not found")
    # Without "die" the model is no motor of the catalogue (a vehicle, a robot arm): it has no application values.
    if any("/" in data[k] or "\\" in data[k] or data[k] in (".", "..") for k in ("die", "config") if k in data):
        raise HTTPException(404, "model not found")
    try:
        solidcraft_queue.configs_of(data)
    except ValueError as error:
        log.error("cad editor: model.json of %s: %s", mid, error)
        raise HTTPException(404, "model not found")
    return p, data


def _project_model(mid: str) -> tuple[Path, dict[str, Any]]:
    from motor_ai_sim.development import project_cad as PC
    if not _ID.fullmatch(mid or "") or not mid.startswith("prj-"):
        raise HTTPException(404, "model not found")
    p = PC._root() / mid
    if p.is_symlink() or not p.is_dir() or (p / "model.json").is_symlink():
        raise HTTPException(404, "model not found")
    row = json_store.read_json(p / "model.json", None)
    if not isinstance(row, dict) or row.get("id") != mid or not isinstance(row.get("projects"), list):
        raise HTTPException(404, "model not found")
    return p, row


def _authorized_project_model(mid: str, user: dict, name: str | None = None) -> tuple[Path, dict]:
    """The agent/admin bridge retains its route gate and adds the per-project work flag."""
    from motor_ai_sim.development import project_cad as PC
    p, row = _project_model(mid)
    def visible(pid: str, model: dict) -> bool:
        project = PC.store.get_project(pid) if PC.store.valid_id(pid) else None
        return bool(project and PC.access.can_view(user, project) and PC.work_visible(user, project, model))
    allowed = [pid for pid in row["projects"] if isinstance(pid, str) and visible(pid, row)]
    if not allowed:
        raise HTTPException(404, "model not found")
    if name is not None:
        if not _NAME.fullmatch(name):
            raise HTTPException(404, "version not found")
        count = [0]
        def visit(pid: str, model_id: str, version: int, ancestors: set[str]) -> None:
            if model_id in ancestors or len(ancestors) > PC._assembly.MAX_DEPTH or count[0] > PC._assembly.MAX_INSTANCES:
                raise HTTPException(404, "No 3-D view")
            folder, model = PC._model(pid, model_id)
            if not visible(pid, model):
                raise HTTPException(404, "No 3-D view")
            source = PC._version_file(folder, version)
            for ref in (PC._assembly._parts(source, generic=True) if "parts" in _meta(source) else []):
                count[0] += 1
                visit(ref["project_id"], ref["model_id"], ref["version"], ancestors | {model_id})
        try:
            visit(allowed[0], mid, int(name[1:5]), set())
        except (HTTPException, OSError, ValueError, TypeError):
            raise HTTPException(404, "No 3-D view") from None
    return p, row


def _catalogue_for(mid: str, user: dict, name: str | None = None) -> tuple[Path, dict]:
    """An adopted original is not an alias around its destination's current access rule."""
    p, row = _model(mid)
    if row.get("moved_to"):
        _authorized_project_model(str(row["moved_to"]), user, name)
    return p, row


def _project_ticket_allowed(mid: str, rec: dict) -> None:
    """A short-lived capability cannot outlive its issuer's account, project or nested-model access."""
    from motor_ai_sim import users
    from motor_ai_sim.development import project_cad as PC
    guard = rec.get("access")
    if not isinstance(guard, dict):
        raise HTTPException(404, "invalid ticket")
    user = users.get_user(str(guard.get("email") or ""))
    pid, number = guard.get("project_id"), guard.get("version")
    if (not user or user.get("disabled") or not isinstance(pid, str) or not PC.store.valid_id(pid)
            or isinstance(number, bool) or not isinstance(number, int)):
        raise HTTPException(404, "invalid ticket")
    user = {**user, "email": guard["email"]}
    project = PC.store.get_project(pid)
    p, row = PC._model(pid, mid)
    if not project or not PC.may_edit(user, project) or not PC.may_view(user, project, row):
        raise HTTPException(404, "invalid ticket")
    _authorized_project_model(mid, user, "v%04d.sc" % number)


def _moved(p: Path) -> None:
    row = json_store.read_json(p / "model.json", {})
    if isinstance(row, dict) and row.get("moved_to"):
        raise HTTPException(409, {"message": f"Model moved to {row['moved_to']}", "moved_to": row["moved_to"]})


def _versions(p: Path) -> list[Path]:
    return sorted((x for x in p.glob("v[0-9][0-9][0-9][0-9].sc")
                   if x.is_file() and x.resolve().is_relative_to(p.resolve())), key=lambda x: x.name)


def _file(p: Path, name: str) -> Path:
    if not _NAME.fullmatch(name):
        raise HTTPException(404, "version not found")
    target = p / name
    if not target.is_file() or not target.resolve().is_relative_to(p.resolve()):
        raise HTTPException(404, "version not found")
    return target


def _meta(path: Path) -> dict[str, Any]:
    """What is written beside a version; an older version without it, or a damaged note, has an empty one."""
    side = path.with_suffix(".meta.json")
    try:
        data = json.loads(side.read_text(encoding="utf-8")) if side.resolve().is_relative_to(path.parent.resolve()) else {}
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def _format(path: Path, first: bool) -> str:
    """``sc``: the editor opens the file itself (the imported model, and a return to it); ``json``: design text."""
    known = _meta(path).get("format")
    return known if known in ("sc", "json") else "sc" if first else "json"


def _row(path: Path, first: bool) -> dict[str, Any]:
    meta, stat = _meta(path), path.stat()
    text = lambda k: meta[k] if isinstance(meta.get(k), str) else ""
    out = {"version": path.name, "number": int(path.name[1:5]), "format": _format(path, first), "size": stat.st_size,
            "at": text("at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)),
            "author": text("author"), "note": text("note"), "based_on": text("based_on") or None}
    if "profile_differs_from_catalogue" in meta:
        out["profile_differs"] = meta["profile_differs_from_catalogue"] is True and _differs_now(path)
    return out


_DIFFERS_S = 60
_differs_seen: dict[str, tuple[Any, float, bool]] = {}


def _differs_now(path: Path) -> bool:
    """A stored mark is only a reason to look: versions marked for a changed sketch, or without any catalogue record, lose it here.

    The answer is kept for a minute, because the page asks for the list every few seconds."""
    try:
        record = path.parent / "model.json"
        model = json.loads(record.read_text(encoding="utf-8"))
        if not isinstance(model, dict) or not model.get("die"):
            return False
        here, own, now = path.stat(), record.stat(), time.monotonic()
        stamp = (here.st_mtime_ns, here.st_size, own.st_mtime_ns)
        seen = _differs_seen.get(str(path))
        if seen and seen[0] == stamp and now - seen[1] < _DIFFERS_S:
            return seen[2]
        answer = bool(_profile_status(model, profile_lock.parse_design(path), path.parent)["differs"])
    except (OSError, ValueError, profile_lock.ProfileLockError):
        return False
    if len(_differs_seen) > 2000:
        _differs_seen.clear()
    _differs_seen[str(path)] = (stamp, now, answer)
    return answer


def _line(value: Any, limit: int, what: str) -> str:
    """One short line of text from a request."""
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise HTTPException(400, f"{what} must be one line of at most {limit} characters")
    return value.strip()


def _author(user: dict, session: Any) -> str:
    """Who stored it: the account; an agent account is shared, so its session name stands in front."""
    account = str(user.get("email") or user.get("uid") or "")
    name = _line(session, MAX_SESSION, "session") if user.get("agent") else ""
    return f"{name} ({account})" if name else account


def _atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try: os.unlink(tmp)
        except FileNotFoundError: pass

@contextmanager
def _model_lock(p: Path):
    """OS lock releases on process exit; contention has a bounded wait."""
    lock = p / ".cad-editor.lock"
    if not lock.resolve().is_relative_to(p.resolve()):
        raise HTTPException(503, "model storage unavailable")
    with open(lock, "a+b") as stream:
        deadline = time.monotonic() + 10
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    if not stream.read(1):
                        stream.write(b"0")
                        stream.flush()
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise HTTPException(503, "model storage busy")
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _ticket_path() -> Path:
    return _models().parent / ".tickets"


def _new_ticket(mid: str, name: str, fill, *, access_record: dict | None = None) -> str:
    """The address, good for 120 s, of the bytes ``fill(path)`` puts beside the ticket."""
    root = _ticket_path()
    root.mkdir(parents=True, exist_ok=True)
    _prune_tickets(root)
    token = secrets.token_urlsafe(32)
    held = root / (token + ".sc")
    try:
        fill(held)
        _atomic(root / token, json.dumps({"model": mid, "name": name, "expires": time.time() + 120, **({"access": access_record} if access_record is not None else {})}, separators=(",", ":")).encode())
    except BaseException:
        held.unlink(missing_ok=True)
        raise
    return f"/api/cad-editor/open/{token}/{name}"


def packed_ticket(mid: str, name: str, content_sha256: str, *, access_record: dict | None = None) -> tuple[str, str, str] | None:
    """``(address, name, packed_sha256)`` of the packed copy of one stored version, None where there is none of exactly this design.  The caller
    has checked who asks.  The editor names a design after its file, so the address ends with the design's own name, as far as an address can."""
    out = _models().parent / ("project_files" if mid.startswith("prj-") else "files")
    found = solidcraft_queue.packed_file(out, mid, name, content_sha256, PINNED_VERSION)
    if found is None:
        return None
    path, sha, own = found
    file = (re.sub(r"[^A-Za-z0-9._-]+", "_", own).strip("._-")[:90] or "model") + ".sc"

    def fill(held: Path) -> None:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("the packed file is damaged")
        _atomic(held, data)

    try:
        return _new_ticket(mid, file, fill, access_record=access_record), own, sha
    except (OSError, ValueError) as error:                      # the stored version is opened instead
        log.error("cad editor: packed file of %s %s: %s", mid, name, error)
        return None


def _prune_tickets(root: Path) -> None:
    now = time.time()
    for path in root.iterdir():
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", path.name) or not path.is_file():
            continue
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            expired = not isinstance(rec, dict) or rec.get("expires", 0) <= now
        except (OSError, ValueError, TypeError):
            expired = True
        if expired:
            path.unlink(missing_ok=True)
            (root / (path.name + ".sc")).unlink(missing_ok=True)


@router.get("/models")
def list_models(_user: dict = Depends(admin_or_agent)):
    out = []
    root = _models()
    for p in sorted(root.iterdir()) if root.is_dir() else []:
        try:
            folder, meta = _model(p.name)
            if meta.get("moved_to"):
                continue
            versions = _versions(folder)
        except HTTPException:
            continue
        if versions:
            newest = _row(versions[-1], len(versions) == 1)
            out.append({**meta, "version": versions[-1].name,
                        "format": _format(versions[-1], len(versions) == 1),
                        **({"profile_differs": newest["profile_differs"]} if "profile_differs" in newest else {})})
    from motor_ai_sim.development import project_cad as PC
    for row in PC._all():
        try:
            p, row = _authorized_project_model(row["id"], _user)
            versions = PC._versions(p)
            if versions:
                newest = _row(versions[-1], False)
                motor = {k: row[k] for k in ("die", "config", "configs") if k in row}      # a motor of the catalogue: Geometry shows its files
                out.append({**motor, "id": row["id"], "title": row["title"], "projects": [pid for pid in row["projects"] if (project := PC.store.get_project(pid))
                                         and PC.access.can_view(_user, project) and PC.work_visible(_user, project, row)],
                            "for_work": row.get("for_work") is True, "project": True, "version": versions[-1].name,
                            "format": "json",
                            **({"profile_differs": newest["profile_differs"]} if "profile_differs" in newest else {})})
        except (HTTPException, KeyError):
            continue
    return JSONResponse({"models": out}, headers=_HEADERS)


@router.get("/models/{mid}/section-source")
def section_source(mid: str, _admin: dict = Depends(require_admin)):
    """The administrator's section choice for isolated comparison runs."""
    from motor_ai_sim.model_section.switch import read_selection

    folder, _ = _catalogue_for(mid, _admin)
    try:
        choice = read_selection(folder)
    except (OSError, ValueError) as error:
        raise HTTPException(409, str(error)) from error
    return JSONResponse({**choice, "scope": "trial"}, headers=_HEADERS)


@router.put("/models/{mid}/section-source")
def set_section_source(mid: str, body: dict = Body(...), _admin: dict = Depends(require_admin)):
    """Pin a trial source; production and optimisation retain the present section."""
    folder, meta = _catalogue_for(mid, _admin)
    if not meta.get("die"):
        raise HTTPException(400, "a calculation section needs a motor model")
    if set(body) - {"source", "version", "spec"} or body.get("source") not in ("cadquery", "solidcraft"):
        raise HTTPException(400, "source must be cadquery or solidcraft")
    choice = {"source": body["source"]}
    with _model_lock(folder):
        target = folder / "section-source.json"
        if target.is_symlink() or not target.resolve().is_relative_to(folder.resolve()):
            raise HTTPException(503, "section choice storage unavailable")
        if choice["source"] == "solidcraft":
            if not isinstance(body.get("version"), str) or not isinstance(body.get("spec"), dict) or not body["spec"]:
                raise HTTPException(400, "SolidCraft needs a pinned version and a section specification")
            model = _file(folder, body["version"])
            choice.update(version=model.name, model_sha256=hashlib.sha256(model.read_bytes()).hexdigest(), spec=body["spec"])
        try:
            raw = json.dumps(choice, allow_nan=False, sort_keys=True).encode("utf-8")
        except (ValueError, TypeError) as error:
            raise HTTPException(400, "section specification must be finite JSON") from error
        if len(raw) > 65536:
            raise HTTPException(400, "section specification is too large")
        _atomic(target, raw)
    return JSONResponse({**choice, "scope": "trial"}, headers=_HEADERS)


@router.post("/models/{mid}/ticket")
def ticket(mid: str, body: dict = Body(default={}), _admin: dict = Depends(require_admin)):
    """``{"version"?, "packed"?}``: the address of the stored file, or with ``packed`` of its packed copy (``packed`` in the answer says which)."""
    p, _ = _catalogue_for(mid, _admin)
    _moved(p)
    # The ticket holds the bytes it was made for, whatever happens to the name.
    with _model_lock(p):
        versions = _versions(p)
        name = str((body or {}).get("version") or (versions[-1].name if versions else ""))
        target = _file(p, name)
        made = packed_ticket(mid, name, hashlib.sha256(target.read_bytes()).hexdigest()) if (body or {}).get("packed") is True else None
        address = made[0] if made else _new_ticket(mid, name, lambda held: os.link(target, held))
        packed_state = (solidcraft_queue.packed_state(p.parent, _models().parent / ("project_files" if mid.startswith("prj-") else "files"), mid, name)
                        if (body or {}).get("packed") is True and not made else None)
    packed_size = (_ticket_path() / (address.split("/")[-2] + ".sc")).stat().st_size if made else None
    return JSONResponse({"path": address, "version": name, "packed": made is not None,
                         **({"name": made[1], "packed_sha256": made[2], "packed_size": packed_size} if made else {}),
                         **({"packed_state": packed_state} if packed_state else {}),
                         "expires_in": 120},
                        headers=_HEADERS)


@router.get("/open/{token}/{name}")
def open_file(token: str, name: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token): raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    if not _OPEN_NAME.fullmatch(name): raise HTTPException(404, "file not found", headers=_HEADERS)
    tp = _ticket_path() / token
    if not tp.is_file() or not tp.resolve().is_relative_to(_ticket_path().resolve()):
        raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    try: rec = json.loads(tp.read_text(encoding="utf-8"))
    except (OSError, ValueError): raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    if (not isinstance(rec, dict) or not isinstance(rec.get("expires"), (int, float))
            or not math.isfinite(rec["expires"]) or rec["expires"] <= time.time()
            or rec.get("name") != name):
        raise HTTPException(404, "expired ticket", headers=_HEADERS)
    try:
        mid = str(rec.get("model", ""))
        if mid.startswith("prj-"):
            _project_ticket_allowed(mid, rec)
        elif _model(mid)[1].get("moved_to"):
            raise HTTPException(404, "invalid ticket")
    except HTTPException:
        raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    target = _ticket_path() / (token + ".sc")
    if not target.is_file() or not target.resolve().is_relative_to(_ticket_path().resolve()):
        raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    return PackedFileResponse(target, media_type="application/octet-stream", headers=_HEADERS)


@router.get("/models/{mid}/versions/{name}")
def read_version(mid: str, name: str, _admin: dict = Depends(require_admin)):
    project = mid.startswith("prj-")
    p, _ = _authorized_project_model(mid, _admin, name) if project else _catalogue_for(mid, _admin, name)
    if project:
        from motor_ai_sim.development import project_cad as PC
        if not _NAME.fullmatch(name):
            raise HTTPException(404, "version not found")
        with _model_lock(p):
            target = PC._version_file(p, int(name[1:5]))
            content = target.read_bytes()
            if hashlib.sha256(content).hexdigest() != _meta(target).get("sha256"):
                raise HTTPException(409, "version integrity check failed")
        return JSONResponse({"version": name, "format": "json", "text": content.decode("utf-8")}, headers=_HEADERS)
    with _model_lock(p):
        versions = _versions(p)
        target = _file(p, name)
        if not versions or _format(target, name == versions[0].name) == "sc":
            raise HTTPException(400, "original design must be opened in the editor")
        if target.stat().st_size > MAX_DESIGN:
            raise HTTPException(413, "design exceeds 16 MiB")
        text = target.read_text(encoding="utf-8")
    return JSONResponse({"version": name, "format": "json", "text": text}, headers=_HEADERS)


@router.get("/models/{mid}/history")
def history(mid: str, _user: dict = Depends(admin_or_agent)):
    """Every stored version, the newest first."""
    if mid.startswith("prj-"):
        from motor_ai_sim.development import project_cad as PC
        p, _ = _authorized_project_model(mid, _user)
        versions = PC._versions(p)
        return JSONResponse({"versions": [_row(v, False) for v in reversed(versions)]}, headers=_HEADERS)
    p, _ = _catalogue_for(mid, _user)
    versions = _versions(p)
    return JSONResponse({"versions": [_row(v, v is versions[0]) for v in reversed(versions)]}, headers=_HEADERS)


@router.get("/models/{mid}/versions/{name}/file")
def version_file(mid: str, name: str, _user: dict = Depends(admin_or_agent)):
    """The bytes of one version, for the command line."""
    if mid.startswith("prj-"):
        from motor_ai_sim.development import project_cad as PC
        p, _ = _authorized_project_model(mid, _user, name)
        if not _NAME.fullmatch(name):
            raise HTTPException(404, "version not found")
        target = PC._version_file(p, int(name[1:5]))
        if hashlib.sha256(target.read_bytes()).hexdigest() != _meta(target).get("sha256"):
            raise HTTPException(409, "version integrity check failed")
        return FileResponse(target, media_type="application/octet-stream", headers={**_HEADERS, "X-Model-Format": "json"})
    p, _ = _catalogue_for(mid, _user, name)
    target = _file(p, name)
    return FileResponse(target, media_type="application/octet-stream",
                        headers={**_HEADERS, "X-Model-Format": _format(target, target.name == _versions(p)[0].name)})


def _made(mid: str, name: str, config: str) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """``(model, state, folder)`` of the files made from one stored version for one configuration (empty: the main one)."""
    project = mid.startswith("prj-")
    p, meta = _project_model(mid) if project else _model(mid)
    if project and not meta.get("die"):      # only a motor of the catalogue has files here; every other project model stays inside its project
        raise HTTPException(404, "model not found")
    _file(p, name)
    try:
        configs = solidcraft_queue.configs_of(meta)
    except ValueError:
        raise HTTPException(404, "model not found")
    meta = {"config": "", **meta}
    config = config or meta["config"]
    if config not in (configs or (meta["config"],)):
        raise HTTPException(404, "this model has no such configuration")
    meta = {**meta, "config": config}
    job = (mid, name, config, configs[config]) if configs else (mid, name)
    out = _models().parent / ("project_files" if project else "files")
    folder = solidcraft_queue.folder(out, *job[:3])
    if not folder.resolve().is_relative_to(out.resolve()):
        raise HTTPException(404, "version not found")
    return meta, solidcraft_queue.read_state(out, *job) or {"state": "waiting", "message": ""}, folder


def _made_file(mid: str, name: str, file: str, config: str) -> tuple[dict[str, Any], Path, dict[str, Any]]:
    meta, state, folder = _made(mid, name, config)
    path = folder / file
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8")) if state["state"] == "done" else {}
        row = manifest["files"][file]
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(404, "the files of this version are not ready")
    if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
        raise HTTPException(404, "the files of this version are not ready")
    return meta, path, {**row, "program": manifest.get("program"), "built_at": manifest.get("built_at")}


@router.get("/models/{mid}/versions/{name}/files")
def made_files(mid: str, name: str, config: str = "", _admin: dict = Depends(require_admin)):
    """Are the STEP and the 3-D view of this version ready: waiting, building, lost, failed (``message`` says why) or done."""
    if mid.startswith("prj-"):
        _authorized_project_model(mid, _admin, name)
    else:
        _catalogue_for(mid, _admin, name)
    _, state, folder = _made(mid, name, config)
    out = {"state": state["state"], "message": str(state.get("message") or "")}
    if state["state"] == "done":
        try:
            man = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            out.update(bodies=man["bodies"], built_at=man["built_at"], view_sha256=man["files"]["view.glb"]["sha256"],
                       step_bytes=man["files"]["model.step"]["bytes"])
        except (OSError, ValueError, KeyError, TypeError):
            out = {"state": "failed", "message": "The files of this version cannot be read."}
    return JSONResponse(out, headers=_HEADERS)


@router.get("/models/{mid}/versions/{name}/view.glb")
def made_view(mid: str, name: str, request: Request, config: str = "", _admin: dict = Depends(require_admin)):
    from motor_ai_sim.routes.model3d import _serve_view

    if mid.startswith("prj-"):
        _authorized_project_model(mid, _admin, name)
    else:
        _catalogue_for(mid, _admin, name)
    _, path, row = _made_file(mid, name, "view.glb", config)
    return _serve_view(request, {"path": str(path), "sha256": row["sha256"]})


@router.get("/models/{mid}/versions/{name}/model.step")
def made_step(mid: str, name: str, request: Request, config: str = "", _admin: dict = Depends(require_admin)):
    """The STEP of this version, stamped and logged like every STEP download (``routes.model3d.get_step``)."""
    from motor_ai_sim import model3d as M, users
    from motor_ai_sim.client_ip import from_request

    if mid.startswith("prj-"):
        _authorized_project_model(mid, _admin, name)
    else:
        _catalogue_for(mid, _admin, name)
    meta, path, row = _made_file(mid, name, "model.step", config)
    who = auth.caller_identity(request.headers.get("authorization"))
    rec = users.get_user(who["id"]) or {}
    now = datetime.datetime.now(datetime.timezone.utc)
    die = meta.get("die", "")
    motor = (die and M.find(die, meta["config"]) or {}).get("motor_id") or ("%s-%s" % (mid, meta["config"]) if solidcraft_queue.configs_of(meta) else mid)
    customer, basis = M.customer_name(who, rec), M.nda_basis(who, rec)
    recipient, download_id = M.recipient_of(who, rec, basis), M.new_download_id(now)
    version = "SolidCraft model %s, built %s" % (name[:5], row["built_at"])
    file = M.download_name(motor, customer, now.date())
    stamp = M.build_stamp(download_id=download_id, motor_id=motor, version=version, day=now.date(), recipient=recipient, basis=basis)
    data = M.stamp_step(path.read_bytes(), filename=file, customer=customer, day=now.date(), motor_id=motor, version=version, stamp=stamp,
                        made_by=("SolidCraft", "SolidCraft %s" % row["program"]))
    try:
        M.log_download(dict(download_id=download_id, user=who["id"], email=recipient["email"], name=customer, role=who.get("role"),
                            company=recipient["company"], nda=basis["type"] != "internal", nda_basis=basis, die=die,
                            config=meta["config"], motor_id=motor, kind="step", file=file, source_file="%s/%s" % (mid, name),
                            source_sha256=row["sha256"], sha256=M.sha256_bytes(data), bytes=len(data), built_at=row["built_at"],
                            ip=from_request(request), user_agent=request.headers.get("user-agent", "")[:300]))
    except OSError as error:
        log.error("cad editor: download log not writable (%s) - download refused", error)
        raise HTTPException(503, "Download log unavailable; try again later.")
    return Response(data, media_type="model/step", headers={**_HEADERS, "Content-Disposition": 'attachment; filename="%s"' % file})


def _geometry(meta: dict[str, Any]) -> list[dict[str, Any]]:
    from motor_ai_sim.config import get_config
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    from motor_ai_sim.routes.fusion import _map_doc, _specs
    from motor_ai_sim.workspace import resolve_config_file, resolve_die_dir

    die, config = meta.get("die"), meta.get("config")
    if not die or not config:
        raise HTTPException(404, "model geometry source not found")
    die_dir = resolve_die_dir(die)
    cfg_file = resolve_config_file(die, config)
    die_file = die_dir / "die.yaml" if die_dir is not None else None
    if (die_dir is None or cfg_file is None
            or die_file is None or not die_file.resolve().is_relative_to(die_dir.resolve())
            or not cfg_file.resolve().is_relative_to(die_dir.resolve())):
        raise HTTPException(404, "model geometry source not found")
    try:
        die_doc = yaml.safe_load(die_file.read_text(encoding="utf-8"))
        cfg_doc = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
        geo = resolve_geometry(die_doc, cfg_doc)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise HTTPException(422, f"model geometry cannot be resolved: {error}")
    mapping_doc = _map_doc()
    mapping = mapping_doc.get("map") or {}
    mapped_units = mapping_doc.get("legacy_fusion_names_approved_2026_09_25") or {}
    specs = _specs(die, config)
    schema = get_config().get("geometry_schema") or {}
    rows = []
    for key in mapping:
        spec = specs.get(key, {})
        raw = geo.get(key)
        value = raw if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw) else None
        reason = ("unavailable in application geometry" if value is None else
                  "excluded by parameter mapping" if spec.get("ignore") else
                  "constant parameter mapping" if spec.get("has_const") else None)
        declared_unit = (schema.get(key) or {}).get("unit")
        if declared_unit is None:
            declared_unit = (mapped_units.get(key) or {}).get("unit")
        rows.append({"key": key, "name": spec.get("name", key), "value": value,
                     "unit": "mm" if declared_unit == "mm" else "",
                     "scale": spec.get("scale", 1), "reason": reason})
    return rows


@router.get("/models/{mid}/parameters")
def parameters(mid: str, _admin: dict = Depends(require_admin)):
    _, meta = _catalogue_for(mid, _admin)
    return JSONResponse({"parameters": _geometry(meta) if "die" in meta else []}, headers=_HEADERS)


def _check_design(text: Any) -> bytes:
    if not isinstance(text, str):
        raise HTTPException(400, "design text is required")
    try:
        content = text.encode("utf-8")
    except UnicodeEncodeError:
        raise HTTPException(400, "design text is not UTF-8")
    if len(content) > MAX_DESIGN:
        raise HTTPException(413, "design exceeds 16 MiB")
    try:
        doc = json.loads(text, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
                         parse_float=_finite_float)
    except (ValueError, RecursionError):
        raise HTTPException(400, "design text is not JSON")
    # Browser API documents JSON text but publishes no strict design schema.
    if (not isinstance(doc, dict) or not any(k in doc for k in ("features", "timeline", "components"))
            or not any(isinstance(doc.get(k), (list, dict)) for k in ("features", "timeline", "components"))):
        raise HTTPException(400, "design text is not a model design")
    return content


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite number")
    return number


def _profile_catalogue(model: dict[str, Any], config_name: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve the stored die and configuration without changing either record."""
    die = str(model.get("die") or "")
    configs = model.get("configs")
    config = str(config_name or model.get("config") or
                 (next(iter(configs)) if isinstance(configs, dict) and configs else
                  configs[0] if isinstance(configs, list) and configs else ""))
    if not die:
        return None, "Catalogue reference is not known; the last stored version is the reference."
    from motor_ai_sim.workspace import resolve_config_file, resolve_die_dir
    try:
        folder = resolve_die_dir(die)
        cfg = resolve_config_file(die, config) if config else None
    except (OSError, ValueError):
        return None, "Catalogue reference cannot be read; the last stored version is the reference."
    die_file = folder / "die.yaml" if folder is not None else None
    if not die_file or not die_file.is_file():
        return None, "Catalogue reference cannot be read; the last stored version is the reference."
    try:
        die_doc = yaml.safe_load(die_file.read_text(encoding="utf-8"))
        config_doc = yaml.safe_load(cfg.read_text(encoding="utf-8")) if cfg and cfg.is_file() else {}
        geometry = die_doc.get("geometry") if isinstance(die_doc, dict) else None
        overrides = config_doc.get("geometry_overrides", {}) if isinstance(config_doc, dict) else None
        if not isinstance(geometry, dict) or not isinstance(overrides, dict):
            raise ValueError("catalogue geometry is invalid")
        geometry = {**geometry, **overrides}
        if not cfg or not cfg.is_file():
            geometry.pop("motor_length", None)
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as exc:
        log.warning("cad editor: catalogue geometry unavailable for %s: %s", die, exc)
        return None, "Catalogue reference cannot be resolved; the last stored version is the reference."
    return {"geometry": geometry}, (None if cfg and cfg.is_file() else "No configuration in the catalogue.")


def _profile_status(model: dict[str, Any], doc: dict[str, Any], p: Path | None = None) -> dict[str, Any]:
    """``differs`` / ``differences``: locked VALUES against a catalogue record that is known, nothing else.

    ``since_first``: what changed against the first version (protected features, locked values that came or went); it is
    kept with the version and is no statement about the catalogue."""
    from motor_ai_sim.cad import profile_lock
    locked = profile_lock.locked_model(model, doc)
    die = str(model.get("die") or "")
    unlock_name = die or str(model.get("title") or "")
    unlock_name_kind = "die" if die else "model"
    configs = model.get("configs")
    config_names = [str(x) for x in configs] if isinstance(configs, (list, dict)) else []
    if model.get("config") and str(model["config"]) not in config_names:
        config_names.insert(0, str(model["config"]))
    if not locked:
        return {"locked": False, "locked_keys": [], "derived_keys": [], "die": die, "unlock_name": unlock_name,
                "unlock_name_kind": unlock_name_kind, "configs": config_names,
                "in_production": False, "differs": False, "differences": [], "warnings": [],
                "catalogue_complete": True, "no_catalogue_config": False,
                "since_first": [], "model_values": {}, "model_expressions": {}}
    catalogue, warning = _profile_catalogue(model)
    diffs = profile_lock.catalogue_differences(model, doc, catalogue) if catalogue is not None else []
    # A formula that cannot be worked out here says nothing about its value.
    worked_out, known_numbers = profile_lock.evaluated_values(doc), profile_lock.evaluated_values(catalogue or {})
    unproven = [d["key"] for d in diffs if isinstance(profile_lock.parameters(doc).get(d["key"]), str)
                and worked_out.get(d["key"]) is None and known_numbers.get(d["key"]) is not None]
    diffs = [d for d in diffs if d["key"] not in unproven]
    original_values: dict[str, Any] | None = None
    alternate_warnings: list[str] = []
    if unproven:
        alternate_warnings.append("Numeric catalogue agreement cannot be proved for: %s." % ", ".join(sorted(unproven)))
    catalogue_complete = catalogue is not None
    no_catalogue_config = bool(die and warning == "No configuration in the catalogue.")
    reference_values = profile_lock.parameters(catalogue) if catalogue is not None else {}
    present_values = profile_lock.parameters(doc)
    unresolved_keys = ((set(present_values) & profile_lock.PROFILE_KEYS) -
                       (set(reference_values) & profile_lock.LOCKED_KEYS))
    if no_catalogue_config:
        unresolved_keys.discard("motor_length")
    if unresolved_keys:
        catalogue_complete = False
        alternate_warnings.append("Catalogue agreement cannot be proved for: %s." %
                                  ", ".join(sorted(unresolved_keys)))
    if isinstance(configs, dict):
        for name, overrides in configs.items():
            if not isinstance(name, str) or not isinstance(overrides, dict):
                alternate_warnings.append("Configuration profile reference is invalid.")
                continue
            reference, problem = _profile_catalogue(model, name)
            if problem == "No configuration in the catalogue.":
                no_catalogue_config = True
            if problem and problem != "No configuration in the catalogue.":
                catalogue_complete = False
                alternate_warnings.append("%s: %s" % (name, problem))
                continue
            reference_values_for_config = profile_lock.parameters(reference)
            local_overrides = {k: v for k, v in overrides.items()
                               if not (problem == "No configuration in the catalogue." and k == "motor_length")}
            selected = {k: reference_values_for_config[k] for k in local_overrides if k in reference_values_for_config}
            local = profile_lock.catalogue_differences(model, {"parameters": local_overrides}, {"parameters": selected})
            diffs.extend({"key": "%s:%s" % (name, d["key"]), "model": d.get("model"),
                          "catalogue": d.get("catalogue")} for d in local)
            missing = (set(local_overrides) & profile_lock.PROFILE_KEYS) - (set(selected) & profile_lock.LOCKED_KEYS)
            if missing:
                catalogue_complete = False
                alternate_warnings.append("%s: Catalogue agreement cannot be proved for: %s." %
                                          (name, ", ".join(sorted(missing))))
    config_cells = profile_lock.config_values(doc)
    original_config_cells: dict[str, Any] = {}
    for cell, value in sorted(config_cells.items()):
        _, name, key = cell.split(":", 2)
        if name not in config_names:
            config_names.append(name)
        reference, problem = _profile_catalogue(model, name)
        if problem == "No configuration in the catalogue.":
            no_catalogue_config = True
        if problem and problem != "No configuration in the catalogue.":
            catalogue_complete = False
            alternate_warnings.append("%s: %s" % (name, problem))
            continue
        reference_raw = profile_lock.parameters(reference)
        if problem == "No configuration in the catalogue." and key == "motor_length":
            continue
        if key not in profile_lock.LOCKED_KEYS or key not in reference_raw:
            catalogue_complete = False
            alternate_warnings.append("%s: Catalogue agreement cannot be proved for %s." % (name, key))
            continue
        reference_value = profile_lock.evaluated_values(reference).get(key)
        if not isinstance(value, (int, float)) or reference_value is None:
            catalogue_complete = False
            alternate_warnings.append("%s: Numeric catalogue agreement cannot be proved for %s." % (name, key))
        elif not math.isclose(value, reference_value, rel_tol=0, abs_tol=1e-9):
            diffs.append({"key": cell, "model": value, "catalogue": reference_value})
    since_first: list[str] = []
    structural_differs = False
    structural_warnings: list[str] = []
    if p is not None:
        versions = _versions(p)
        if versions:
            try:
                original = profile_lock.parse_design(versions[0])
                original_values = profile_lock.parameters(original)
                original_config_cells = profile_lock.config_values(original)
                structural = profile_lock.structural_differences(original, doc)
                structural_differs = bool(structural["changes"])
                since_first.extend(str(change["key"]) for change in structural["changes"])
                structural_warnings = structural["warnings"]
            except (OSError, profile_lock.ProfileLockError):
                catalogue_complete = False
                structural_warnings = ["Original protected features cannot be read; structural catalogue agreement is unproven."]
    if original_values is not None:
        first_keys = set(original_values) & profile_lock.PROFILE_KEYS
        current_keys = set(present_values) & profile_lock.PROFILE_KEYS
        for key in sorted(first_keys - current_keys):
            if key in reference_values and key in profile_lock.LOCKED_KEYS:
                diffs.append({"key": key, "model": "(missing)", "catalogue": reference_values[key]})
        since_first.extend(sorted(first_keys ^ current_keys))
    since_first.extend(sorted(set(original_config_cells) - set(config_cells)))
    try:
        from motor_ai_sim.production.store import production_exists
        in_production = bool(die and any(production_exists(die, c) for c in config_names))
    except (OSError, ValueError):
        in_production = False
    keys = profile_lock.protected_names(doc)
    expressions = profile_lock.parameters(doc)
    values = profile_lock.evaluated_values(doc)
    return {"locked": True, "locked_keys": keys, "derived_keys": profile_lock.formula_names(doc), "die": die, "unlock_name": unlock_name,
            "unlock_name_kind": unlock_name_kind,
            "configs": config_names, "in_production": in_production, "differs": bool(diffs),
            "differences": [{"name": d["key"], "model": d.get("model"), "catalogue": d.get("catalogue")} for d in diffs],
            "warnings": ([warning] if warning and warning != "No configuration in the catalogue." else [])
                        + alternate_warnings + structural_warnings,
            "catalogue_complete": catalogue_complete,
            "no_catalogue_config": no_catalogue_config,
            "structural_differs": structural_differs,
            "since_first": list(dict.fromkeys(since_first)),
            "model_values": {k: values[k] for k in keys if k in values},
            "model_expressions": {k: expressions[k] for k in keys if k in expressions}}


def _profile_audit(p: Path, model: dict[str, Any], change: dict[str, Any]) -> None:
    """Record an authorized profile change beside the model and in each project history."""
    audit_file = p / "profile_audit.json"
    def append(doc: list) -> list:
        if not isinstance(doc, list):
            doc = []
        doc.append(change)
        return doc
    json_store.mutate_json(audit_file, append, default=[])
    if p.name.startswith("prj-"):
        from motor_ai_sim.development import store
        for project_id in dict.fromkeys(model.get("projects") or []):
            store.append_audit(project_id, change.get("stored_by") or change["who"], "cad.profile_change", "cad", p.name, change)


def _store(p: Path, versions: list[Path], based: Any, content: bytes, meta: dict[str, Any], user: dict | None = None) -> dict[str, Any]:
    """Write the next version; the caller holds the lock.  ``based`` must be the newest version: nobody's work is covered unseen."""
    newest = versions[-1].name if versions else None
    if based != newest:
        raise HTTPException(409, "based_on is not the newest version")
    if not versions:
        raise HTTPException(409, "model has no imported design")
    if not isinstance(user, dict) or not str(user.get("email") or user.get("uid") or "").strip():
        # A stored profile grant is usable only by an authenticated account.
        user = None
    # Version writers already hold the model lock and have passed their route's
    # access gate.  Use the record beside these versions; a legacy, unregistered
    # folder has no catalogue identity and uses its own previous version.
    model_file = p / "model.json"
    if model_file.is_symlink():
        raise HTTPException(409, "Stored model metadata cannot be read")
    try:
        model = json.loads(model_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        model = {}
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "Stored model metadata cannot be read") from exc
    else:
        if (not isinstance(model, dict) or model.get("id") != p.name
                or not isinstance(model.get("title"), str) or not model["title"]
                or any(k in model and (not isinstance(model[k], str) or not model[k])
                       for k in ("die", "config"))
                or (p.name.startswith("prj-") and not isinstance(model.get("projects"), list))):
            raise HTTPException(409, "Stored model metadata is invalid")
    from motor_ai_sim.development import profile_unlock
    source = versions[-1]
    try:
        source_meta = _meta(source)
        source_bytes = source.read_bytes()
        digest = source_meta.get("sha256")
        if digest is not None and (not isinstance(digest, str) or hashlib.sha256(source_bytes).hexdigest() != digest):
            raise profile_lock.ProfileLockError("the base version integrity check failed")
        base_doc = profile_lock.parse_design(source_bytes)
    except (OSError, profile_lock.ProfileLockError) as exc:
        raise HTTPException(409, "The base version cannot be read: %s" % exc) from exc
    try:
        new_doc = profile_lock.parse_design(content)
        locked = profile_lock.locked_model(model, new_doc)
    except profile_lock.ProfileLockError as exc:
        raise HTTPException(422, str(exc)) from exc
    locked = locked or profile_lock.locked_model(model, base_doc)
    grant_record = None
    change_record = None
    warnings: list[str] = []
    if locked:
        try:
            comparison = profile_lock.compare(model, base_doc, new_doc)
        except profile_lock.ProfileLockError as exc:
            raise HTTPException(422, str(exc)) from exc
        changes = comparison["changes"]
        warnings = comparison["warnings"]
        grant_record = profile_unlock.current(p, user, str(model.get("die") or model.get("title") or ""),
                                              newest, "die" if model.get("die") else "model")
        if changes and not grant_record:
            triples = [(d["key"], d.get("old"), d.get("new")) for d in changes]
            raise HTTPException(409, {"code": "profile_locked", "message": profile_lock.refusal(triples),
                                      "changes": [{"name": d["key"], "old": d.get("old"), "new": d.get("new")}
                                                  for d in changes]})
        if changes:
            stored_by = str(user.get("email") or user.get("uid") or "").strip()
            change_record = {"who": grant_record["email"], "when": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             "reason": grant_record["reason"], "values": changes, "warnings": warnings,
                             "unlocked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(grant_record["at"]))),
                             "stored_by": stored_by, "stored_by_agent": bool(user.get("agent")),
                             "stored_as": str(meta.get("author") or "")}
            meta["profile_unlock"] = change_record
        try:
            status = _profile_status(model, new_doc, p)
        except profile_lock.ProfileLockError as exc:
            raise HTTPException(422, str(exc)) from exc
        meta["profile_differs_from_catalogue"] = status["differs"]
        if status["since_first"]:
            meta["profile_since_first"] = status["since_first"]
        if status["warnings"] or warnings:
            meta["profile_warnings"] = status["warnings"] + warnings
    number = int(newest[1:5]) + 1
    if number > 9999:
        raise HTTPException(409, "model version limit reached")
    target = p / f"v{number:04d}.sc"
    if target.exists():
        raise HTTPException(409, "version already exists")
    if change_record:
        # Record the authorized attempt before publishing a version. A failed
        # write can leave an attempt, but cannot leave an unaudited profile.
        try:
            _profile_audit(p, model, {**change_record, "version": target.name,
                                      "model_id": p.name, "state": "authorized_attempt"})
        except Exception as exc:
            raise HTTPException(503, "The profile audit could not be written; the version was not stored") from exc
    meta = {**meta, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "based_on": newest}
    # The note first: a version is never there without its author.  Without a version its note is not read, and the next save replaces it.
    _atomic(target.with_suffix(".meta.json"), json.dumps(meta, ensure_ascii=False).encode("utf-8"))
    # Identical design bytes may already have verified artifacts. Stage them before
    # publishing the source, so the worker cannot race this version into a build.
    reused_packed = False
    try:
        outputs = _models().parent / ("project_files" if p.name.startswith("prj-") else "files")
        reused_packed, _ = solidcraft_queue.reuse_saved_version(outputs, p.name, target.name,
                                                                 hashlib.sha256(content).hexdigest())
    except (OSError, ValueError):
        log.exception("cad editor: artifact reuse failed for %s", p.name)
    _atomic(target, content)
    if reused_packed:
        try:
            solidcraft_queue._prune_packed(solidcraft_queue.folder(outputs, p.name, target.name), whole=False)
        except OSError:
            log.exception("cad editor: packed retention cleanup failed for %s", p.name)
    if grant_record:
        try:
            if change_record:
                profile_unlock.consume(p, grant_record)
            else:
                profile_unlock.follow(p, grant_record, target.name)
        except OSError:
            # The grant still names the version before this one: it opens nothing any more.
            log.exception("cad editor: profile grant update failed for %s", p.name)
    return {"version": target.name, "format": meta["format"], "based_on": newest}


def _save_locked(p: Path, based: Any, content: bytes, author: str = "", note: str = "", user: dict | None = None) -> dict[str, Any]:
    with _model_lock(p):
        _moved(p)
        return _store(p, _versions(p), based, content, {"author": author, "note": note, "format": "json"}, user)


def _return_locked(p: Path, name: str, based: Any, author: str, user: dict | None = None) -> dict[str, Any]:
    with _model_lock(p):
        _moved(p)
        versions = _versions(p)
        source = _file(p, name)
        if versions and source.name == versions[-1].name:
            raise HTTPException(400, "this is the newest version already")
        meta = {"author": author, "note": f"returned to version {int(name[1:5])}", "returned_to": name,
                "format": _format(source, source.name == versions[0].name)}
        return _store(p, versions, based, source.read_bytes(), meta, user)


def _project_write(mid: str, p: Path, based: Any, content: bytes,
                   user: dict, author: str, note: str, source_name: str | None = None) -> dict:
    from motor_ai_sim.development import cad_write_right as W, project_cad as PC
    try:
        with W.automatic(mid, PC.PM._email(user)), _model_lock(p), json_store.lock_for(p / "model.json"):
            row = _authorized_project_model(mid, user)[1]
            versions = PC._versions(p)
            newest = versions[-1].name
            if based != newest:
                raise HTTPException(409, "based_on is not the newest version")
            _authorized_project_model(mid, user, source_name if source_name is not None else newest)
            if source_name is not None and not _NAME.fullmatch(source_name):
                raise HTTPException(404, "version not found")
            source = PC._version_file(p, int(source_name[1:5])) if source_name is not None else None
            if source is not None:
                if source.name == newest:
                    raise HTTPException(400, "this is the newest version already")
                content = source.read_bytes()
                if hashlib.sha256(content).hexdigest() != _meta(source).get("sha256"):
                    raise HTTPException(409, "version integrity check failed")
                try:
                    content = PC._design(content.decode("utf-8"))
                except UnicodeDecodeError as exc:
                    raise HTTPException(422, "invalid stored design") from exc
            meta = PC._meta(user, note if source is None else f"returned to version {int(source_name[1:5])}", content)
            meta["author"] = author
            if source is not None:
                meta["returned_to"] = source_name
            pins_at = source if source is not None else versions[-1]
            if "parts" in _meta(pins_at):
                pins = PC._assembly._parts(pins_at, generic=True)
                meta["parts"] = pins
                meta["assembly_sha256"] = PC._assembly.parts_digest(meta["sha256"], pins)
            result = _store(p, versions, based, content, meta, user)
        for project_id in dict.fromkeys(row["projects"]):
            PC._audit(project_id, user, "cad.return" if source is not None else "cad.save", mid,
                      {"version": int(result["version"][1:5]), "based_on": based, "note": meta["note"]})
        return result
    except W.RightLost as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/models/{mid}/return")
def return_to(mid: str, body: dict = Body(default={}), user: dict = Depends(admin_or_agent)):
    """The content of an older version becomes the newest version; everything between stays."""
    if mid.startswith("prj-"):
        p, row = _authorized_project_model(mid, user)
        author = _author(user, body.get("session"))
        return JSONResponse(_project_write(mid, p, body.get("based_on"), b"", user, author, "",
                                           str(body.get("version") or "")), headers=_HEADERS)
    p, _ = _catalogue_for(mid, user)
    author = _author(user, body.get("session"))
    return JSONResponse(_return_locked(p, str(body.get("version") or ""), body.get("based_on"), author, user), headers=_HEADERS)


@router.put("/models/{mid}")
async def save(mid: str, request: Request, user: dict = Depends(admin_or_agent)):
    project = mid.startswith("prj-")
    p, row = _authorized_project_model(mid, user) if project else _catalogue_for(mid, user)
    chunks = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_DESIGN:
            raise HTTPException(413, "request exceeds 16 MiB design limit")
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
                          parse_float=_finite_float)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise HTTPException(400, "request must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "request must be an object")
    if project:
        from motor_ai_sim.development import project_cad as PC
        content = PC._design(body.get("text"))
        note, author = _line(body.get("note"), MAX_NOTE, "note"), _author(user, body.get("session"))
        if user.get("agent") and not note:
            raise HTTPException(400, "an agent says in a note what was changed")
        return JSONResponse(await run_in_threadpool(_project_write, mid, p, body.get("based_on"),
                                                    content, user, author, note), headers=_HEADERS)
    content = _check_design(body.get("text"))
    note, author = _line(body.get("note"), MAX_NOTE, "note"), _author(user, body.get("session"))
    if user.get("agent") and not note:
        raise HTTPException(400, "an agent says in a note what was changed")
    result = await run_in_threadpool(_save_locked, p, body.get("based_on"), content, author, note, user)
    return JSONResponse(result, headers=_HEADERS)

@router.patch("/models/{mid}")
def rename_project_model(mid: str, body: dict = Body(...), user: dict = Depends(admin_or_agent)):
    """The title of a project's model, by whoever may save a version of it here.  A motor's model keeps the name of its motor."""
    from motor_ai_sim.development import project_cad as PC
    p, _row_now = _authorized_project_model(mid, user)
    if set(body) != {"title"}:
        raise HTTPException(422, "Send exactly title")
    row = PC.rename(p, user, body["title"], lambda: _authorized_project_model(mid, user))
    return JSONResponse({"id": mid, "title": row["title"]}, headers=_HEADERS)


@router.get("/models/{mid}/profile")
def profile_status(mid: str, version: str = "", authorization: str | None = Header(default=None),
                   user: dict = Depends(admin_or_agent)):
    """The profile state of one visible stored version, including catalogue drift."""
    from motor_ai_sim.development import profile_unlock
    p, model = _authorized_project_model(mid, user) if mid.startswith("prj-") else _catalogue_for(mid, user)
    versions = _versions(p)
    if not versions:
        raise HTTPException(404, "version not found")
    target = _file(p, version) if version else versions[-1]
    try:
        raw = target.read_bytes()
        sha = _meta(target).get("sha256")
        if sha is not None and hashlib.sha256(raw).hexdigest() != sha:
            raise profile_lock.ProfileLockError("stored version integrity check failed")
        doc = profile_lock.parse_design(raw)
        status = _profile_status(model, doc, p)
    except (OSError, profile_lock.ProfileLockError) as exc:
        raise HTTPException(409, "The stored profile cannot be read: %s" % exc) from exc
    can_unlock = bool(status["locked"] and status["unlock_name"] and
                      profile_unlock.person_admin(user, authorization, session=True))
    current = profile_unlock.current(p, user, status["unlock_name"], versions[-1].name,
                                     status["unlock_name_kind"])
    return JSONResponse({**status, "can_unlock": can_unlock,
                         "unlock_expires_at": current["expires_at"] if current else None}, headers=_HEADERS)


@router.post("/models/{mid}/profile-unlock")
async def unlock_profile(mid: str, request: Request, authorization: str | None = Header(default=None),
                         user: dict = Depends(require_admin)):
    """Grant a direct signed-in person one profile-changing save for fifteen minutes."""
    from motor_ai_sim.development import profile_unlock
    if request_path(request) != "/api/cad-editor/models/%s/profile-unlock" % mid:
        raise HTTPException(404, "model not found")
    if not profile_unlock.person_admin(user, authorization, session=True):
        raise HTTPException(403, "Only a signed-in person who is an administrator may unlock a profile")
    p, model = _authorized_project_model(mid, user) if mid.startswith("prj-") else _catalogue_for(mid, user)
    raw = await request.body()
    if len(raw) > 4096:
        raise HTTPException(413, "Unlock request is too large")
    try:
        body = json.loads(raw)
    except (UnicodeError, ValueError):
        raise HTTPException(400, "Unlock request must be JSON")
    if not isinstance(body, dict) or set(body) not in ({"die", "reason"}, {"unlock_name", "reason"}):
        raise HTTPException(400, "Send unlock_name and reason")
    unlock_name = body.get("unlock_name", body.get("die"))
    reason = body.get("reason")
    expected_name = str(model.get("die") or model.get("title") or "")
    unlock_name_kind = "die" if model.get("die") else "model"
    if not isinstance(unlock_name, str) or not expected_name or unlock_name != expected_name:
        raise HTTPException(422, "Type the %s name exactly to unlock the profile" % unlock_name_kind)
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500 or "\n" in reason or "\r" in reason:
        raise HTTPException(422, "A reason is required on one line (up to 500 characters)")
    with _model_lock(p):
        versions = _versions(p)
        if not versions:
            raise HTTPException(409, "Model has no stored design")
        try:
            raw_base = versions[-1].read_bytes()
            digest = _meta(versions[-1]).get("sha256")
            if digest is not None and hashlib.sha256(raw_base).hexdigest() != digest:
                raise profile_lock.ProfileLockError("stored version integrity check failed")
            doc = profile_lock.parse_design(raw_base)
        except (OSError, profile_lock.ProfileLockError) as exc:
            raise HTTPException(409, "The base version cannot be read: %s" % exc) from exc
        if not profile_lock.locked_model(model, doc):
            raise HTTPException(409, "This model has no profile to unlock")
        grant_record = profile_unlock.grant(p, user, unlock_name, versions[-1].name, reason.strip(), unlock_name_kind)
    return JSONResponse({"unlocked": True, "version": versions[-1].name,
                         "expires_at": grant_record["expires_at"], "expires_in": profile_unlock.GRANT_SECONDS}, headers=_HEADERS)


@router.post("/projects/{project_id}/models")
async def create_project_model(project_id: str, request: Request, user: dict = Depends(admin_or_agent)):
    """Create the project's first draft through the same bounded store as the page."""
    from motor_ai_sim.development import project_cad as PC
    project = PC.store.get_project(project_id) if PC.store.valid_id(project_id) else None
    if project is None or not PC.access.can_view(user, project):
        raise HTTPException(404, "Project not found")
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_DESIGN:
            raise HTTPException(413, "request exceeds 16 MiB design limit")
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
                          parse_float=_finite_float)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise HTTPException(400, "request must be JSON")
    if not isinstance(body, dict) or set(body) - {"title", "text", "note", "session"}:
        raise HTTPException(400, "Send title, text, note and optional session")
    title, note = PC._title(body.get("title")), _line(body.get("note"), MAX_NOTE, "note")
    if user.get("agent") and not note:
        raise HTTPException(400, "an agent says in a note what was changed")
    content = PC._design(body.get("text"))
    created = await run_in_threadpool(PC.create, project_id, user, title, content, note, _author(user, body.get("session")))
    # Creation never grants read access, even to its author.
    return JSONResponse({"id": created["id"], "version": created["version"], "for_work": created["for_work"]}, headers=_HEADERS)
