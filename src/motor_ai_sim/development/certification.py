"""The "Certification" section of a customer project (owner 2026-12-05): what safety testing and certification the customer needs.

``/api/projects/{project_id}/certification``:

* read        everybody who may view the project (members, MOTRES staff); a factory (``oem``) account never.  The answer carries the
              form, who may edit it, the change history and the files, and the standards list the form chooses from;
* write       the project OWNER, every project MEMBER (customer or engineer) and global admins; a global engineer who is not a member
              only reads (the same split as the specification: staff test and recommend, the customer states what is needed).  The
              request carries the ``version`` the caller read: a stale page is a 409, nothing is overwritten;
* history     every change is one row (who, when, which field, from -> to) kept in the section's own store, and a project audit row
              (``certification.update`` / ``certification.upload`` / ``certification.remove``) written together with the change;
* files       the customer's own standard lists and test requirements: a PDF, DOCX, PNG or JPEG whose bytes match its name, up to
              ``MAX_BYTES``; removing one only archives it (the row and the bytes stay, the history says who removed it).

The list the certificates are chosen FROM is not in the page: ``/api/certification/standards`` (any signed-in account reads, a global
admin replaces) is stored in the server's shared store (``<shared root>/certification/standards.json``, the project store's
``.certification`` folder in development); without a stored list the built-in seed below is served.  An entry removed from the list
stays readable in the projects that picked it.  No prices anywhere in this section.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import secrets
from pathlib import Path
from typing import Any, Iterator, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from motor_ai_sim import auth, json_store
from motor_ai_sim.development import access, store
from motor_ai_sim.development.file_structure import DOC_EXT, content_matches
from motor_ai_sim.development.project_uploads import bounded_form, flush_events, queue_event

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects", tags=["development-certification"])
standards_router = APIRouter(prefix="/api/certification", tags=["certification-standards"])

CERT_JSON = "certification/certification.json"
FILES_DIR = "certification/files"
MAX_BYTES = 20 * 1024 * 1024
_CHUNK = 1024 * 1024
MAX_FILES = 40
NOTES_MAX = 4000
OTHER_MAX = 300
STANDARDS_MAX = 80

MARKETS = ("EU", "UK", "USA", "Canada", "China", "other")
SCOPES = ("", "machine_only", "complete_product")
CERTIFIERS = ("", "customer", "help_needed")
FORM_FIELDS = ("markets", "markets_other", "standards", "standards_other", "scope", "certifier", "wanted_date", "notes")

#: the built-in seed of the list the certificates are chosen from (owner 2026-12-05); the admin edits the stored copy
SEED_STANDARDS: list[dict] = [
    {"id": "ce-lvd", "code": "CE - Low Voltage Directive 2014/35/EU", "title": "CE marking, Low Voltage Directive",
     "description": "Electrical safety of equipment between 50 and 1000 V AC / 75 and 1500 V DC sold in the EU.",
     "zh": {"title": "CE 标志,低压指令", "description": "在欧盟销售的 50-1000 V 交流 / 75-1500 V 直流设备的电气安全。"}},
    {"id": "ce-emc", "code": "CE - EMC 2014/30/EU", "title": "CE marking, electromagnetic compatibility",
     "description": "Limits on the electromagnetic disturbance a product emits and the disturbance it must withstand (EU).",
     "zh": {"title": "CE 标志,电磁兼容", "description": "产品发射的电磁干扰限值及其必须承受的抗扰度(欧盟)。"}},
    {"id": "rohs", "code": "RoHS 2011/65/EU", "title": "Restriction of hazardous substances",
     "description": "Limits on lead, mercury, cadmium and other hazardous substances in electrical products (EU).",
     "zh": {"title": "有害物质限制", "description": "限制电气产品中的铅、汞、镉等有害物质(欧盟)。"}},
    {"id": "reach", "code": "REACH", "title": "Registration, evaluation and authorisation of chemicals",
     "description": "Declaration of substances of very high concern contained in the product (EU).",
     "zh": {"title": "化学品注册、评估和授权", "description": "声明产品中含有的高度关注物质(欧盟)。"}},
    {"id": "ukca", "code": "UKCA", "title": "UK Conformity Assessed marking",
     "description": "The marking that replaces CE for products placed on the market in Great Britain.",
     "zh": {"title": "英国合格评定标志", "description": "在英国大不列颠市场销售的产品所用的、取代 CE 的标志。"}},
    {"id": "ul-1004-1", "code": "UL 1004-1 (motors)", "title": "Rotating electrical machines, general requirements",
     "description": "North American safety standard for motors; the base of UL recognition (USA, Canada).",
     "zh": {"title": "旋转电机通用要求", "description": "北美电机安全标准,UL 认可的基础(美国、加拿大)。"}},
    {"id": "iec-60034-1", "code": "IEC 60034-1 (rating and performance)", "title": "Rotating electrical machines, rating and performance",
     "description": "Rating, duty types, temperature rise and tests that define what a machine's nameplate promises.",
     "zh": {"title": "旋转电机定额和性能", "description": "定义铭牌承诺的定额、工作制、温升和试验。"}},
    {"id": "iec-60034-5", "code": "IEC 60034-5 (IP)", "title": "Degrees of protection of rotating machines (IP code)",
     "description": "How well the housing keeps out dust, objects and water, written as the IP code.",
     "zh": {"title": "旋转电机外壳防护等级(IP 代码)", "description": "外壳防尘、防异物和防水的能力,以 IP 代码表示。"}},
    {"id": "iec-60085", "code": "IEC 60085 (insulation class)", "title": "Thermal evaluation and classification of electrical insulation",
     "description": "The insulation temperature class (for example B, F, H) and what it allows.",
     "zh": {"title": "电气绝缘的热评定和分级", "description": "绝缘耐热等级(例如 B、F、H)及其允许的温度。"}},
    {"id": "iec-61400-2", "code": "IEC 61400-2 (small wind turbines)", "title": "Small wind turbines",
     "description": "Design requirements for small wind turbines, including the generator's safety and load cases.",
     "zh": {"title": "小型风力发电机组", "description": "小型风力发电机组的设计要求,包括发电机安全和载荷工况。"}},
    {"id": "ccc", "code": "CCC (China)", "title": "China Compulsory Certification",
     "description": "Mandatory product certification for the listed product categories sold in China.",
     "zh": {"title": "中国强制性产品认证", "description": "在中国销售的目录内产品类别须通过的强制认证。"}},
]


def _email(user: dict) -> str:
    return str(user.get("email") or "").strip().lower()


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


# ── who may do what ───────────────────────────────────────────────────────────

def may_read(user: dict, project: dict) -> bool:
    """Everybody who may view the project, except a factory account and an MCP agent."""
    if not user or auth._AGENT_USER.get() is not None:
        return False
    if str(user.get("role") or "").lower() == "oem":
        return False
    return access.can_view(user, project)


def may_edit(user: dict, project: dict) -> bool:
    """The project owner, every project member and global admins; not a global engineer who is no member, not an agent, not a factory account."""
    if not may_read(user, project):
        return False
    if str(user.get("role") or "").lower() == "admin":
        return True
    return access.membership(_email(user), project) in ("owner", "engineer", "customer")


def _context(request: Request, project_id: str, *, edit: bool = False) -> tuple[dict, dict]:
    if not store.valid_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    user, project, _role = access.require_project(request, project_id)
    if not may_read(user, project):
        raise HTTPException(status_code=404, detail="Project not found")
    if edit and not may_edit(user, project):
        raise HTTPException(status_code=403, detail="Only the project owner, its members and admins can change the certification form")
    return user, project


# ── the list the certificates are chosen from ───────────────────────────────────

def standards_root() -> Path:
    env = (os.environ.get("MOTRES_CERTIFICATION_STORE_ROOT") or "").strip()
    if env:
        return Path(env).expanduser()
    if (os.environ.get("SHARED_ROOT") or "").strip():
        try:
            from motor_ai_sim.workspace import shared_root
            return Path(str(shared_root())) / "certification"
        except Exception:                                   # noqa: BLE001 - no workspace layer in this process
            pass
    return store.root() / ".certification"


def _standards_file() -> Path:
    return standards_root() / "standards.json"


def _clean_text(value: Any, limit: int, field: str, *, multiline: bool = False) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    if multiline:
        text = "\n".join(" ".join("".join(ch if ch.isprintable() else " " for ch in line).split()) for line in value.replace("\r", "").split("\n")).strip()
    else:
        text = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    if len(text) > limit:
        raise ValueError(f"{field} must have at most {limit} characters")
    return text


_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def validate_standards(doc: Any) -> list[dict]:
    """The list as the admin sends it (``{"standards": [...]}`` or the bare list): every entry has a unique ``id`` (lowercase, digits, dashes),
    a ``code``, a ``title`` and a short plain ``description``; ``zh`` (``title`` / ``description``) is optional.  ``ValueError`` names the problem."""
    rows = doc.get("standards") if isinstance(doc, dict) else doc
    if not isinstance(rows, list) or not rows:
        raise ValueError("standards must be a non-empty list")
    if len(rows) > STANDARDS_MAX:
        raise ValueError(f"at most {STANDARDS_MAX} standards")
    out, seen = [], set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"entry {i} must be an object")
        sid = str(row.get("id") or "").strip().lower()
        if not _ID_RE.fullmatch(sid):
            raise ValueError(f"entry {i}: id must be lowercase letters, digits and dashes (at most 40)")
        if sid in seen:
            raise ValueError(f"entry {i}: id '{sid}' is used twice")
        seen.add(sid)
        code = _clean_text(row.get("code"), 120, f"entry {i} code")
        title = _clean_text(row.get("title"), 160, f"entry {i} title")
        desc = _clean_text(row.get("description"), 400, f"entry {i} description")
        if not code:
            raise ValueError(f"entry {i}: code is required")
        entry = {"id": sid, "code": code, "title": title, "description": desc}
        zh = row.get("zh")
        if isinstance(zh, dict):
            z = {"title": _clean_text(zh.get("title"), 160, f"entry {i} zh title"), "description": _clean_text(zh.get("description"), 400, f"entry {i} zh description")}
            if z["title"] or z["description"]:
                entry["zh"] = z
        out.append(entry)
    return out


def standards() -> list[dict]:
    """The stored list, or the built-in seed when nothing valid is stored."""
    try:
        return validate_standards(json.loads(_standards_file().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return json.loads(json.dumps(SEED_STANDARDS))


def _standards_admin(request: Request) -> dict:
    user = access.require_signed_in(request)
    if str(user.get("role") or "").lower() != "admin" or auth._AGENT_USER.get() is not None:
        raise HTTPException(status_code=403, detail="Only MOTRES admins edit the standards list")
    return user


@standards_router.get("/standards")
def get_standards(request: Request):
    access.require_signed_in(request)
    return {"standards": standards(), "stored": _standards_file().is_file()}


@standards_router.put("/standards")
async def put_standards(request: Request):
    user = _standards_admin(request)
    try:
        body = await request.json()
    except Exception:                                       # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid JSON")
    try:
        rows = validate_standards(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    path = _standards_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        json_store.atomic_write_json(path, {"standards": rows, "updated_at": _now(), "updated_by": _email(user)})
    except OSError as exc:
        log.error("certification: standards list not writable (%s)", exc)
        raise HTTPException(status_code=503, detail="The standards store is not writable")
    log.info("certification: standards list replaced by %s (%d entries)", _email(user), len(rows))
    return {"standards": rows, "stored": True}


# ── the project form ──────────────────────────────────────────────────────────

def _blank_form() -> dict:
    return {"markets": [], "markets_other": "", "standards": [], "standards_other": "", "scope": "", "certifier": "", "wanted_date": "", "notes": ""}


def _defaults(doc: dict) -> dict:
    doc.setdefault("version", 0)
    doc.setdefault("form", _blank_form())
    doc["form"] = {**_blank_form(), **(doc["form"] if isinstance(doc["form"], dict) else {})}
    doc.setdefault("history", [])
    doc.setdefault("files", [])
    return doc


def load(project_id: str) -> dict:
    doc = store.load_json(project_id, CERT_JSON, {})
    return _defaults(doc if isinstance(doc, dict) else {})


def _mutate(project_id: str, mutator) -> dict:
    out: dict = {}

    def apply(doc: dict) -> None:
        mutator(_defaults(doc))
        out.update(json.loads(json.dumps(doc)))

    store.mutate_json(project_id, CERT_JSON, apply, default={})
    return out


def _flush(project_id: str) -> None:
    try:
        flush_events(project_id, CERT_JSON)
    except OSError as exc:
        log.error("project certification: audit not writable (%s) - change refused", exc)
        raise HTTPException(status_code=503, detail="Audit log unavailable; try again later.")


def _flush_after(project_id: str) -> None:
    try:
        flush_events(project_id, CERT_JSON)
    except Exception as exc:                                # noqa: BLE001
        log.error("project certification: audit row left pending (%s); written by the next call", exc)


def clean_form(raw: Any, previous: dict, known_ids: set[str]) -> dict:
    """The form as the caller sent it, validated; ``ValueError`` names the field.  A standard already stored in the project stays accepted
    even when the admin has removed it from the list since."""
    if not isinstance(raw, dict):
        raise ValueError("form must be an object")
    out = dict(previous)
    if "markets" in raw:
        m = raw["markets"]
        if not isinstance(m, list) or any(not isinstance(x, str) or x not in MARKETS for x in m):
            raise ValueError("markets must be a list of: " + ", ".join(MARKETS))
        out["markets"] = [x for x in MARKETS if x in m]
    if "standards" in raw:
        s = raw["standards"]
        if not isinstance(s, list) or any(not isinstance(x, str) for x in s):
            raise ValueError("standards must be a list of ids")
        allowed = set(known_ids) | set(previous.get("standards") or [])
        bad = [x for x in s if x not in allowed]
        if bad:
            raise ValueError("unknown standard: " + ", ".join(sorted(set(bad))[:5]))
        out["standards"] = list(dict.fromkeys(s))
    for key, limit in (("markets_other", OTHER_MAX), ("standards_other", OTHER_MAX)):
        if key in raw:
            out[key] = _clean_text(raw[key], limit, key)
    if "notes" in raw:
        out["notes"] = _clean_text(raw["notes"], NOTES_MAX, "notes", multiline=True)
    if "scope" in raw:
        if raw["scope"] not in SCOPES:
            raise ValueError("scope must be one of: machine_only, complete_product or empty")
        out["scope"] = raw["scope"]
    if "certifier" in raw:
        if raw["certifier"] not in CERTIFIERS:
            raise ValueError("certifier must be one of: customer, help_needed or empty")
        out["certifier"] = raw["certifier"]
    if "wanted_date" in raw:
        d = raw["wanted_date"]
        if d in (None, ""):
            out["wanted_date"] = ""
        else:
            try:
                out["wanted_date"] = datetime.date.fromisoformat(str(d)).isoformat()
            except ValueError:
                raise ValueError("wanted_date must be a date, YYYY-MM-DD")
    return out


def _short(value: Any) -> Any:
    return value[:200] + "…" if isinstance(value, str) and len(value) > 200 else value


def diff_form(old: dict, new: dict) -> list[dict]:
    return [{"field": k, "from": _short(old.get(k)), "to": _short(new.get(k))} for k in FORM_FIELDS if old.get(k) != new.get(k)]


def _public_file(row: dict) -> dict:
    return {k: row.get(k) for k in ("id", "name", "note", "size", "sha256", "uploaded_at", "uploader_email", "archived", "archived_at", "archived_by")}


def _view(project: dict, user: dict, doc: dict, include_archived: bool = False) -> dict:
    files = [_public_file(f) for f in doc["files"] if include_archived or not f.get("archived")]
    return {"project_id": project.get("id"), "version": int(doc["version"]), "form": doc["form"], "can_edit": may_edit(user, project),
            "history": list(reversed(doc["history"]))[:200], "files": files, "standards": standards(),
            "markets": list(MARKETS), "max_file_mb": MAX_BYTES // (1024 * 1024)}


@router.get("/{project_id}/certification")
def get_certification(request: Request, project_id: str, archived: bool = False):
    user, project = _context(request, project_id)
    _flush_after(project_id)
    return _view(project, user, load(project_id), include_archived=archived and access.is_engineer(user))


@router.put("/{project_id}/certification")
async def put_certification(request: Request, project_id: str):
    user, project = _context(request, project_id, edit=True)
    _flush(project_id)
    try:
        body = await request.json()
    except Exception:                                       # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be an object")
    try:
        seen = int(body.get("version"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="version (the one the page read) is required")
    known = {s["id"] for s in standards()}
    problem: dict = {}

    def apply(doc: dict) -> None:
        if int(doc["version"]) != seen:
            problem["status"], problem["detail"] = 409, "The form was changed by somebody else meanwhile: reload it."
            return
        try:
            new = clean_form(body.get("form"), doc["form"], known)
        except ValueError as exc:
            problem["status"], problem["detail"] = 422, str(exc)
            return
        changes = diff_form(doc["form"], new)
        if not changes:
            return
        doc["form"] = new
        doc["version"] = int(doc["version"]) + 1
        doc["history"].append({"at": _now(), "by": _email(user), "version": doc["version"], "changes": changes})
        queue_event(doc, _email(user), "certification.update", "certification", project_id, {"version": doc["version"], "fields": [c["field"] for c in changes]})

    doc = _mutate(project_id, apply)
    if "detail" in problem:
        raise HTTPException(status_code=problem["status"], detail=problem["detail"])
    _flush_after(project_id)
    return _view(project, user, doc)


# ── files ─────────────────────────────────────────────────────────────────────

def files_dir(project_id: str) -> Path:
    return store.path_for(project_id) / FILES_DIR


def _file_path(project_id: str, file_id: str) -> Path | None:
    if not store.valid_file_id(file_id):
        return None
    candidate = files_dir(project_id) / file_id
    return candidate if candidate.is_file() else None


def _save_stream(project_id: str, file_id: str, chunks: Iterator[bytes], limit: int) -> tuple[int, str]:
    store.ensure_writable()
    if not store.valid_file_id(file_id):
        raise ValueError("invalid file id")
    directory = files_dir(project_id)
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / file_id
    digest = hashlib.sha256()
    size = 0
    try:
        with dest.open("wb") as stream:
            for chunk in chunks:
                size += len(chunk)
                if size > limit:
                    raise ValueError("too_large")
                digest.update(chunk)
                stream.write(chunk)
        if size == 0:
            raise ValueError("empty")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    from motor_ai_sim.private_files import chmod_private
    chmod_private(dest)
    return size, digest.hexdigest()


@router.post("/{project_id}/certification/files")
async def upload_file(request: Request, project_id: str):
    """One file per request: ``file`` and an optional ``note``."""
    user, project = _context(request, project_id, edit=True)
    _flush(project_id)
    form = await bounded_form(request, MAX_BYTES)
    try:
        uploaded = form.get("file")
        if uploaded is None or isinstance(uploaded, str):
            raise HTTPException(status_code=400, detail="No file uploaded")
        name = str(uploaded.filename or "file.pdf")
        if not name.lower().endswith(DOC_EXT):
            raise HTTPException(status_code=422, detail="Allowed files: " + ", ".join(DOC_EXT))
        try:
            note = _clean_text(form.get("note") or "", 300, "note")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        if sum(1 for f in load(project_id)["files"] if not f.get("archived")) >= MAX_FILES:
            raise HTTPException(status_code=409, detail=f"At most {MAX_FILES} files; remove one first")
        file_id = secrets.token_urlsafe(16)

        def chunks() -> Iterator[bytes]:
            while True:
                block = uploaded.file.read(_CHUNK)
                if not block:
                    return
                yield block

        try:
            size, sha256 = await run_in_threadpool(_save_stream, project_id, file_id, chunks(), MAX_BYTES)
        except ValueError as exc:
            if str(exc) == "too_large":
                raise HTTPException(status_code=413, detail="The file is larger than %d MB" % (MAX_BYTES // (1024 * 1024)))
            if str(exc) == "empty":
                raise HTTPException(status_code=400, detail="Empty file")
            raise HTTPException(status_code=400, detail="Invalid upload")
        try:
            ok = await run_in_threadpool(content_matches, files_dir(project_id) / file_id, name)
        except Exception:                                   # noqa: BLE001 - any validation failure is invalid content
            ok = False
        if not ok:
            (files_dir(project_id) / file_id).unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail="The file is not a readable %s" % Path(name).suffix.lstrip(".").upper())
        row = {"id": file_id, "name": name[:200], "note": note, "size": size, "sha256": sha256, "uploaded_at": _now(), "uploader_email": _email(user),
               "archived": False, "archived_at": None}

        def apply(doc: dict) -> None:
            doc["files"].append(row)
            queue_event(doc, _email(user), "certification.upload", "certification", project_id, {"name": row["name"], "sha256": sha256, "size": size})

        try:
            doc = _mutate(project_id, apply)
        except BaseException:
            (files_dir(project_id) / file_id).unlink(missing_ok=True)
            raise
        _flush_after(project_id)
        return _view(project, user, doc)
    finally:
        await form.close()


@router.delete("/{project_id}/certification/files/{file_id}")
def remove_file(request: Request, project_id: str, file_id: str):
    """Archive one file (nothing is deleted)."""
    user, project = _context(request, project_id, edit=True)
    _flush(project_id)
    problem: dict = {}

    def apply(doc: dict) -> None:
        row = next((f for f in doc["files"] if f.get("id") == file_id and not f.get("archived")), None)
        if row is None:
            problem["detail"] = "File not found"
            return
        row["archived"], row["archived_at"], row["archived_by"] = True, _now(), _email(user)
        queue_event(doc, _email(user), "certification.remove", "certification", project_id, {"name": row.get("name"), "sha256": row.get("sha256")})

    doc = _mutate(project_id, apply)
    if "detail" in problem:
        raise HTTPException(status_code=404, detail=problem["detail"])
    _flush_after(project_id)
    return _view(project, user, doc)


@router.get("/{project_id}/certification/files/{file_id}/download")
def download_file(request: Request, project_id: str, file_id: str):
    user, _project = _context(request, project_id)
    staff = access.is_engineer(user)
    row = next((f for f in load(project_id)["files"] if f.get("id") == file_id and (staff or not f.get("archived"))), None)
    path = _file_path(project_id, file_id) if row else None
    if row is None or path is None:
        raise HTTPException(status_code=404, detail="File not found")
    from motor_ai_sim.development.documents import _log_download        # the one traced download log of project files
    _log_download(request, user, project_id, kind="project_certification", file=str(row.get("name") or ""), source_file=file_id,
                  sha256=str(row.get("sha256") or ""), size=int(row.get("size") or 0))
    store.append_audit(project_id, _email(user), "certification.download", "certification", project_id, {"name": row.get("name")})
    return FileResponse(path, media_type="application/octet-stream", filename=str(row.get("name") or "file"), headers={"Cache-Control": "no-store"})
