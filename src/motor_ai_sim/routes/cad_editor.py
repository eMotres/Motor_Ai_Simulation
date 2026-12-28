"""Administrator-only storage bridge for the embedded SolidCraft editor."""
from __future__ import annotations

import json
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
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from motor_ai_sim.auth import require_admin
from motor_ai_sim.workspace import shared_root

router = APIRouter(prefix="/api/cad-editor", tags=["cad-editor"])
MAX_DESIGN = 16 * 1024 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_NAME = re.compile(r"^v\d{4}\.sc$")
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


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
            or not all(isinstance(data.get(k), str) and data[k] for k in ("title", "die", "config"))):
        raise HTTPException(404, "model not found")
    if any("/" in data[k] or "\\" in data[k] or data[k] in (".", "..") for k in ("die", "config")):
        raise HTTPException(404, "model not found")
    return p, data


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
def list_models(_admin: dict = Depends(require_admin)):
    out = []
    root = _models()
    for p in sorted(root.iterdir()) if root.is_dir() else []:
        try:
            folder, meta = _model(p.name)
            versions = _versions(folder)
        except HTTPException:
            continue
        if versions:
            out.append({**meta, "version": versions[-1].name,
                        "format": "sc" if len(versions) == 1 else "json"})
    return JSONResponse({"models": out}, headers=_HEADERS)


@router.post("/models/{mid}/ticket")
def ticket(mid: str, body: dict = Body(default={}), _admin: dict = Depends(require_admin)):
    p, _ = _model(mid)
    token = secrets.token_urlsafe(32); _ticket_path().mkdir(parents=True, exist_ok=True)
    _prune_tickets(_ticket_path())
    # Pin this version's inode for the entire ticket lifetime even if retention prunes its name.
    with _model_lock(p):
        versions = _versions(p)
        name = str((body or {}).get("version") or (versions[-1].name if versions else ""))
        target = _file(p, name)
        os.link(target, _ticket_path() / (token + ".sc"))
        record = json.dumps({"model": mid, "name": name, "expires": time.time() + 120}, separators=(",", ":")).encode()
        try:
            _atomic(_ticket_path() / token, record)
        except Exception:
            (_ticket_path() / (token + ".sc")).unlink(missing_ok=True)
            raise
    return JSONResponse({"path": f"/api/cad-editor/open/{token}/{name}",
                         "version": name, "expires_in": 120}, headers=_HEADERS)


@router.get("/open/{token}/{name}")
def open_file(token: str, name: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token): raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    if not _NAME.fullmatch(name): raise HTTPException(404, "file not found", headers=_HEADERS)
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
        _model(str(rec.get("model", "")))
    except HTTPException:
        raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    target = _ticket_path() / (token + ".sc")
    if not target.is_file() or not target.resolve().is_relative_to(_ticket_path().resolve()):
        raise HTTPException(404, "invalid ticket", headers=_HEADERS)
    return FileResponse(target, media_type="application/octet-stream", headers=_HEADERS)


@router.get("/models/{mid}/versions/{name}")
def read_version(mid: str, name: str, _admin: dict = Depends(require_admin)):
    p, _ = _model(mid)
    with _model_lock(p):
        versions = _versions(p)
        target = _file(p, name)
        if not versions or name == versions[0].name:
            raise HTTPException(400, "original design must be opened in the editor")
        if target.stat().st_size > MAX_DESIGN:
            raise HTTPException(413, "design exceeds 16 MiB")
        text = target.read_text(encoding="utf-8")
    return JSONResponse({"version": name, "format": "json", "text": text}, headers=_HEADERS)


def _geometry(meta: dict[str, Any]) -> list[dict[str, Any]]:
    from motor_ai_sim.config import get_config
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    from motor_ai_sim.routes.fusion import _map_doc, _specs
    from motor_ai_sim.workspace import resolve_config_file, resolve_die_dir

    die, config = meta["die"], meta["config"]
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
    _, meta = _model(mid)
    return JSONResponse({"parameters": _geometry(meta)}, headers=_HEADERS)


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


def _save_locked(p: Path, based: Any, content: bytes) -> dict[str, Any]:
    with _model_lock(p):
        versions = _versions(p); newest = versions[-1].name if versions else None
        if based != newest: raise HTTPException(409, "based_on is not the newest version")
        if not versions:
            raise HTTPException(409, "model has no imported design")
        number = (int(newest[1:5]) + 1) if newest else 1
        if number > 9999:
            raise HTTPException(409, "model version limit reached")
        target = p / f"v{number:04d}.sc"
        if target.exists():
            raise HTTPException(409, "version already exists")
        _atomic(target, content)
        # Imported first file and current plus two preceding saved versions.
        for old in versions[1:-2]:
            old.unlink()
    return {"version": target.name, "format": "json", "based_on": newest}


@router.put("/models/{mid}")
async def save(mid: str, request: Request, _admin: dict = Depends(require_admin)):
    p, _ = _model(mid)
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
    content = _check_design(body.get("text"))
    result = await run_in_threadpool(_save_locked, p, body.get("based_on"), content)
    return JSONResponse(result, headers=_HEADERS)
