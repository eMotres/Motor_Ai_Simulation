"""``/api/projects/{project_id}/schemas``: the diagrams of a project, tab Schemas (``project_schema``; the call for agents: docs/PROJECT_DIAGRAM.md).

* list, one diagram, an earlier version: everybody who may open the project, each with the parts they may open;
* save (``PUT``) and name / first / archive (``PATCH``): whoever may upload documents of the project, a person or an agent account.

A save names the version it was made from; on another present version it is refused (409) with that number and who saved it.  Nothing is
deleted: an archived diagram and every version stay."""
from __future__ import annotations

import datetime
import json
import re
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request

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


def _head(entry: dict, user: dict, names) -> dict:
    note = str(entry.get("note") or "")
    return {"revision": int(entry.get("revision") or 0), "at": entry.get("at"), "by": _by(entry.get("by"), user), "note": "" if names(note) else note}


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
    entry = PS.entries(reader.root).get(schema_id)
    if entry is None and schema_id == PS.MAIN:
        return None
    if entry is None or schema_id != PS.MAIN and _unseen(reader, schema_id, entry):
        raise HTTPException(status_code=404, detail="Diagram not found")
    return entry


def _documents(user: dict, project: dict, role: str, taken: set) -> list[dict]:
    """The diagram documents that can be taken over: what every reader of the project may see, not an internal or price-restricted file."""
    if not access.can_view(user, project):
        return []
    rows = documents._visible(store.load_documents(str(project["id"])), False, prices=False)
    return [{"id": r["id"], "name": r["name"]} for r in rows if str(r.get("name") or "").lower().endswith(PS.SUFFIX) and r["id"] not in taken]


@router.get("/{project_id}/schemas")
def list_schemas(request: Request, project_id: str):
    user, project, role = _readable_project(request, project_id)
    reader, saved = PS._Reader(user, project), PS.entries(project_id)
    unseen = {k for k, e in saved.items() if k != PS.MAIN and _unseen(reader, k, e)}
    names, can_edit = reader.names_hidden(), _can_edit(user, role)
    main = saved.get(PS.MAIN)
    rows = [{"id": PS.MAIN, "name": _name(main or {}, names), "automatic": main is None, **_head(main or {}, user, names)}] if not (main or {}).get("archived") else []
    rows += [{"id": k, "name": _name(e, names), "automatic": False, **_head(e, user, names)} for k, e in saved.items() if k != PS.MAIN and k not in unseen and not e.get("archived")]
    first = PS.first(project_id)
    return {"schemas": rows, "first": first if any(r["id"] == first for r in rows) else rows[0]["id"] if rows else None, "can_edit": can_edit,
            "archived": [{"id": k, "name": _name(e, names)} for k, e in saved.items() if e.get("archived") and k not in unseen] if can_edit else [],
            "documents": _documents(user, project, role, {e.get("document") for e in saved.values()}) if can_edit else []}


def _answer(reader: PS._Reader, schema_id: str, role: str) -> dict:
    entry = _entry(reader, schema_id)
    diagram = PS.fill(reader, entry["diagram"] if entry else None, schema_id == PS.MAIN)
    names = reader.names_hidden()                              # after the reading: a box may point to a project outside the tree
    return {"id": schema_id, "name": _name(entry or {}, names), "automatic": entry is None, **_head(entry or {}, reader.user, names),
            "can_edit": _can_edit(reader.user, role), "diagram": diagram,
            "versions": [_head(row, reader.user, names) for row in reversed((entry or {}).get("versions") or [])]}


@router.get("/{project_id}/schemas/{schema_id}")
def get_schema_diagram(request: Request, project_id: str, schema_id: str):
    user, project, role = _readable_project(request, project_id)
    return _answer(PS._Reader(user, project), schema_id, role)


@router.get("/{project_id}/schemas/{schema_id}/versions/{revision}")
def get_schema_version(request: Request, project_id: str, schema_id: str, revision: int):
    user, project, _role = _readable_project(request, project_id)
    reader = PS._Reader(user, project)
    _entry(reader, schema_id)
    row = PS.version(project_id, schema_id, revision)
    if row is None or schema_id != PS.MAIN and _unseen(reader, schema_id, row):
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


def _source(reader: PS._Reader, project: dict, role: str, schema_id: str, body: dict) -> tuple[Any, dict]:
    """What is to be saved: the diagram itself, a document of the project, or an earlier version."""
    given = [k for k in ("diagram", "document", "version") if body.get(k) is not None]
    if len(given) != 1:
        raise HTTPException(status_code=422, detail="Exactly one of diagram, document or version is needed")
    if given == ["diagram"]:
        return body["diagram"], {}
    if given == ["version"]:
        row = PS.version(reader.root, schema_id, body["version"]) if type(body["version"]) is int else None
        if row is None:
            raise HTTPException(status_code=404, detail="Version not found")
        return reader.hide(row["diagram"]), {"restored": body["version"]}
    document = next((d for d in _documents(reader.user, project, role, set()) if d["id"] == body["document"]), None)
    row = next((r for r in store.load_documents(reader.root) if document and r.get("id") == document["id"]), None)
    path = store.read_document_file(reader.root, str(row.get("file_id") or "")) if row else None
    if path is None:
        raise HTTPException(status_code=404, detail="Document not found, or internal: a diagram is seen by everybody who may open the project")
    if path.stat().st_size > 4 * PS.MAX_BYTES:
        raise HTTPException(status_code=413, detail="The diagram is too large")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), {"document": document["id"]}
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
    """Save a version: ``{revision, name?, note?}`` with ``diagram`` (the drawing), ``document`` (the id of a ``*.diagram.json`` of this project)
    or ``version`` (put an earlier one back).  ``revision`` is the version it was made from, 0 for a diagram that was never saved."""
    _readable_project(request, project_id)
    user, project, role = access.require_project(request, project_id, edit=True)
    body = await _body(request)
    if not _SCHEMA_ID.match(schema_id) or len(schema_id) > 40:
        raise HTTPException(status_code=422, detail="The id of a diagram: small letters, digits and hyphens, at most 40")
    revision, name, note = body.get("revision"), _short(body, "name", _NAME_MAX), _short(body, "note", _NOTE_MAX) or ""
    if type(revision) is not int or revision < 0:
        raise HTTPException(status_code=422, detail="revision: the number of the version this one was made from, 0 for a new diagram")
    reader = PS._Reader(user, project)
    if schema_id != PS.MAIN and not name and schema_id not in PS.entries(project_id):
        raise HTTPException(status_code=422, detail="name: a new diagram needs one")
    raw, more = _source(reader, project, role, schema_id, body)
    at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        saved = PS.save(reader, schema_id, revision, _email(user), at, diagram=PS.incoming(raw), name=name, note=note, **more)
    except PS.Outdated as e:
        present = int(e.present.get("revision") or 0)
        raise HTTPException(status_code=409, detail={"message": f"Version {present} is the present one: nothing was saved. Read it and put your change into it.",
                                                     "revision": present, "by": _by(e.present.get("by"), user), "at": e.present.get("at")})
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"The diagram was not saved: {e}")
    store.append_audit(project_id, _email(user), "update", "schema", schema_id, {"revision": saved["revision"], **more})
    return _answer(PS._Reader(user, project), schema_id, role)


@router.patch("/{project_id}/schemas/{schema_id}")
async def patch_schema_diagram(request: Request, project_id: str, schema_id: str):
    """``{name?, archived?, first?: true}`` of a saved diagram; ``first`` also for the automatic one."""
    _readable_project(request, project_id)
    user, project, _role = access.require_project(request, project_id, edit=True)
    body = await _body(request)
    _entry(PS._Reader(user, project), schema_id)
    name, archived, show_first = _short(body, "name", _NAME_MAX), body.get("archived"), body.get("first") is True
    if name == "" or archived not in (None, True, False) or name is None and archived is None and not show_first:
        raise HTTPException(status_code=422, detail="name, archived or first is needed")
    try:
        PS.change(project_id, schema_id, name=name, archived=archived, show_first=show_first)
    except KeyError:
        raise HTTPException(status_code=409, detail="This diagram is made automatically: save it first")
    store.append_audit(project_id, _email(user), "update", "schema", schema_id,
                       {k: v for k, v in (("name", name), ("archived", archived), ("first", show_first or None)) if v is not None})
    return list_schemas(request, project_id)
