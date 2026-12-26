"""``/api/projects/{project_id}/schemas``: the diagrams of a project, tab Schemas (``project_schema``; the call for agents: docs/PROJECT_DIAGRAM.md).

* list, one diagram, an earlier version: everybody who may open the project, each with the parts they may open;
* save (``PUT``) and name / first / archive (``PATCH``): whoever may upload documents of the project, a person or an agent account.

A diagram is internal (MOTRES staff only) until somebody opens it: a new one of staff or of an agent account is internal unless the call says
otherwise, one taken from a document is what the document is.  While the main diagram is internal, everybody else sees the automatic one.

A save names the version it was made from; on another present version it is refused (409) with that number and who saved it.  Nothing is
deleted: an archived diagram and every version stay."""
from __future__ import annotations

import datetime
import json
import re
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request

from motor_ai_sim import users
from motor_ai_sim.development import access, documents, project_schema as PS, store
from motor_ai_sim.development.routes import _author, _email, _readable_project

router = APIRouter(prefix="/api/projects", tags=["development-schemas"])

_SCHEMA_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NAME_MAX, _NOTE_MAX = 80, 300


def _can_edit(user: dict, role: Optional[str]) -> bool:
    """The right of ``require_project(edit=True)``: the same as for the documents of the project."""
    return access.is_engineer(user) or role in ("owner", "engineer")


def _by(email: Any, user: dict) -> str:
    """Staff see who saved by address, every other member a display name."""
    email = str(email or "")
    return email if access.is_engineer(user) else _author(email)["author_display_name"]


def _inside(user: dict) -> bool:
    """MOTRES staff and the agent accounts of MOTRES; never a customer's agent over MCP."""
    return access.is_engineer(user) or not access._agent_call() and users.is_agent(_email(user))


def _closed(user: dict, entry: Optional[dict]) -> bool:
    """An internal diagram, or an internal version of one, and a reader from outside."""
    return bool((entry or {}).get("internal")) and not _inside(user)


def _open_entries(user: dict, project_id: str) -> dict[str, dict]:
    return {k: e for k, e in PS.entries(project_id).items() if not _closed(user, e)}


def _head(entry: dict, user: dict, names) -> dict:
    note = str(entry.get("note") or "")
    return {**({"internal": True} if entry.get("internal") else {}), "revision": int(entry.get("revision") or 0), "at": entry.get("at"), "by": _by(entry.get("by"), user), "note": "" if names(note) else note}


def _unseen(reader: PS._Reader, schema_id: str, entry: dict) -> bool:
    """A diagram that shows only parts this person may not open, or is called after one: they are not told that it exists."""
    seen = reader.hide(entry["diagram"])
    names = reader.names_hidden()
    return names(schema_id) or names(schema_id.replace("-", " ")) or not seen["groups"] and not seen["nodes"] and bool(entry["diagram"]["groups"] or entry["diagram"]["nodes"])


def _name(entry: dict, names) -> str:
    name = str(entry.get("name") or "")
    return "" if names(name) else name


def _entry(reader: PS._Reader, schema_id: str) -> Optional[dict]:
    """The saved diagram, ``None`` for the automatic one; 404 for everything else."""
    entry = _open_entries(reader.user, reader.root).get(schema_id)
    if entry is None and schema_id == PS.MAIN:
        return None
    if entry is None or schema_id != PS.MAIN and _unseen(reader, schema_id, entry):
        raise HTTPException(status_code=404, detail="Diagram not found")
    return entry


def _documents(user: dict, project: dict, role: str, taken: set) -> list[dict]:
    """The diagram documents this person can take over: an internal one only staff, a price-restricted one nobody."""
    if not access.can_view(user, project):
        return []
    rows = documents._visible(store.load_documents(str(project["id"])), documents._staff(user, role), prices=False)
    return [{"id": r["id"], "name": r["name"], **({"internal": True} if r.get("internal") else {})} for r in rows if str(r.get("name") or "").lower().endswith(PS.SUFFIX) and r["id"] not in taken]


@router.get("/{project_id}/schemas")
def list_schemas(request: Request, project_id: str):
    user, project, role = _readable_project(request, project_id)
    reader, saved = PS._Reader(user, project), _open_entries(user, project_id)
    unseen = {k for k, e in saved.items() if k != PS.MAIN and _unseen(reader, k, e)}
    names, can_edit = reader.names_hidden(), _can_edit(user, role)
    main = saved.get(PS.MAIN)
    rows = [{"id": PS.MAIN, "name": _name(main or {}, names), "automatic": main is None, **_head(main or {}, user, names)}] if not (main or {}).get("archived") else []
    rows += [{"id": k, "name": _name(e, names), "automatic": False, **_head(e, user, names)} for k, e in saved.items() if k != PS.MAIN and k not in unseen and not e.get("archived")]
    first = PS.first(project_id)
    return {"schemas": rows, "first": first if any(r["id"] == first for r in rows) else rows[0]["id"] if rows else None, "can_edit": can_edit, "staff": _inside(user),
            "archived": [{"id": k, "name": _name(e, names)} for k, e in saved.items() if e.get("archived") and k not in unseen] if can_edit else [],
            "documents": _documents(user, project, role, {e.get("document") for e in saved.values()}) if can_edit else []}


def _kept(reader: PS._Reader, schema_id: str) -> bool:
    """There is a diagram under this id that this person is not shown."""
    return _closed(reader.user, PS.entries(reader.root).get(schema_id))


def _answer(reader: PS._Reader, schema_id: str, role: str) -> dict:
    entry = _entry(reader, schema_id)
    diagram = PS.fill(reader, entry["diagram"] if entry else None, schema_id == PS.MAIN)
    names = reader.names_hidden()                              # after the reading: a box may point to a project outside the tree
    return {"id": schema_id, "name": _name(entry or {}, names), "automatic": entry is None, **_head(entry or {}, reader.user, names),
            "can_edit": _can_edit(reader.user, role) and (entry is not None or not _kept(reader, schema_id)), "diagram": diagram,
            "versions": [_head(row, reader.user, names) for row in reversed((entry or {}).get("versions") or []) if not _closed(reader.user, row)]}


@router.get("/{project_id}/schemas/{schema_id}")
def get_schema_diagram(request: Request, project_id: str, schema_id: str):
    user, project, role = _readable_project(request, project_id)
    return _answer(PS._Reader(user, project), schema_id, role)


@router.get("/{project_id}/schemas/{schema_id}/versions/{revision}")
def get_schema_version(request: Request, project_id: str, schema_id: str, revision: int):
    user, project, _role = _readable_project(request, project_id)
    reader = PS._Reader(user, project)
    entry = _entry(reader, schema_id)
    row = PS.version(project_id, schema_id, revision) if entry else None
    if row is None or _closed(user, next((v for v in entry.get("versions") or [] if v["revision"] == revision), None)) or schema_id != PS.MAIN and _unseen(reader, schema_id, row):
        raise HTTPException(status_code=404, detail="Version not found")
    diagram = PS.fill(reader, row["diagram"], False)           # as it was saved: a part that came later is not on an old version
    return {"id": schema_id, **_head(row, user, reader.names_hidden()), "diagram": diagram}


def _short(body: dict, key: str, most: int) -> Optional[str]:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value.strip()) > most or any(ord(c) < 32 for c in value):
        raise HTTPException(status_code=422, detail=f"{key}: a text of at most {most} characters")
    return value.strip()


def _flag(body: dict, key: str) -> Optional[bool]:
    if body.get(key) not in (None, True, False):
        raise HTTPException(status_code=422, detail=f"{key}: true or false")
    return body.get(key)


def _source(reader: PS._Reader, project: dict, role: str, schema_id: str, body: dict) -> tuple[Any, dict]:
    """What is to be saved: the diagram itself, a document of the project, or an earlier version."""
    given = [k for k in ("diagram", "document", "version") if body.get(k) is not None]
    if len(given) != 1:
        raise HTTPException(status_code=422, detail="Exactly one of diagram, document or version is needed")
    if given == ["diagram"]:
        return body["diagram"], {}
    if given == ["version"]:
        row = PS.version(reader.root, schema_id, body["version"]) if type(body["version"]) is int else None
        head = next((v for v in (PS.entries(reader.root).get(schema_id) or {}).get("versions") or [] if v["revision"] == body["version"]), None)
        if row is None or _closed(reader.user, head):
            raise HTTPException(status_code=404, detail="Version not found")
        return reader.hide(row["diagram"]), {"restored": body["version"]}
    document = next((d for d in _documents(reader.user, project, role, set()) if d["id"] == body["document"]), None)
    row = next((r for r in store.load_documents(reader.root) if document and r.get("id") == document["id"]), None)
    path = store.read_document_file(reader.root, str(row.get("file_id") or "")) if row else None
    if path is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if path.stat().st_size > 4 * PS.MAX_BYTES:
        raise HTTPException(status_code=413, detail="The diagram is too large")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), {"document": document["id"], "internal": bool(document.get("internal"))}
    except ValueError:
        raise HTTPException(status_code=422, detail="The document does not hold a diagram")


async def _body(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > 4 * PS.MAX_BYTES:
        raise HTTPException(status_code=413, detail="The diagram is too large")
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="A JSON object is needed")
    return body


@router.put("/{project_id}/schemas/{schema_id}")
async def put_schema_diagram(request: Request, project_id: str, schema_id: str):
    """Save a version: ``{revision, name?, note?, internal?}`` with ``diagram`` (the drawing), ``document`` (the id of a ``*.diagram.json`` of this project)
    or ``version`` (put an earlier one back).  ``revision`` is the version it was made from, 0 for a diagram that was never saved."""
    _readable_project(request, project_id)
    user, project, role = access.require_project(request, project_id, edit=True)
    body = await _body(request)
    if not _SCHEMA_ID.match(schema_id) or len(schema_id) > 40:
        raise HTTPException(status_code=422, detail="The id of a diagram: small letters, digits and hyphens, at most 40")
    revision, name, note = body.get("revision"), _short(body, "name", _NAME_MAX), _short(body, "note", _NOTE_MAX) or ""
    if type(revision) is not int or revision < 0:
        raise HTTPException(status_code=422, detail="revision: the number of the version this one was made from, 0 for a new diagram")
    reader, internal, present = PS._Reader(user, project), _flag(body, "internal"), PS.entries(project_id).get(schema_id)
    if internal and not _inside(user):
        raise HTTPException(status_code=422, detail="internal: only MOTRES staff keep a diagram internal")
    if _closed(user, present):
        raise HTTPException(status_code=403, detail="This diagram cannot be saved from this account: save yours under another name")
    if schema_id != PS.MAIN and not name and present is None:
        raise HTTPException(status_code=422, detail="name: a new diagram needs one")
    raw, more = _source(reader, project, role, schema_id, body)
    of_document = more.pop("internal", None)
    if internal is None and present is None:
        internal = _inside(user) if of_document is None else of_document
    elif internal is None and of_document and not present.get("internal"):
        raise HTTPException(status_code=422, detail="internal: the document is internal and this diagram is not: say true or false")
    at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        saved = PS.save(reader, schema_id, revision, _email(user), at, diagram=PS.incoming(raw), name=name, note=note, internal=internal, **more)
    except PS.Outdated as e:
        present = int(e.present.get("revision") or 0)
        raise HTTPException(status_code=409, detail={"message": f"Version {present} is the present one: nothing was saved. Read it and put your change into it.",
                                                     "revision": present, "by": _by(e.present.get("by"), user), "at": e.present.get("at")})
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"The diagram was not saved: {e}")
    store.append_audit(project_id, _email(user), "update", "schema", schema_id, {"revision": saved["revision"], "internal": bool(saved.get("internal")), **more})
    return _answer(PS._Reader(user, project), schema_id, role)


@router.patch("/{project_id}/schemas/{schema_id}")
async def patch_schema_diagram(request: Request, project_id: str, schema_id: str):
    """``{name?, archived?, internal?, first?: true}`` of a saved diagram; ``first`` also for the automatic one."""
    _readable_project(request, project_id)
    user, project, _role = access.require_project(request, project_id, edit=True)
    body = await _body(request)
    _entry(PS._Reader(user, project), schema_id)
    name, archived, show_first = _short(body, "name", _NAME_MAX), body.get("archived"), body.get("first") is True
    internal = _flag(body, "internal")
    if internal is not None and not _inside(user):
        raise HTTPException(status_code=403, detail="internal: only MOTRES staff decide this")
    if name == "" or archived not in (None, True, False) or name is None and archived is None and internal is None and not show_first:
        raise HTTPException(status_code=422, detail="name, archived, internal or first is needed")
    try:
        PS.change(project_id, schema_id, name=name, archived=archived, internal=internal, show_first=show_first)
    except KeyError:
        raise HTTPException(status_code=409, detail="This diagram is made automatically: save it first")
    store.append_audit(project_id, _email(user), "update", "schema", schema_id,
                       {k: v for k, v in (("name", name), ("archived", archived), ("internal", internal), ("first", show_first or None)) if v is not None})
    return list_schemas(request, project_id)
