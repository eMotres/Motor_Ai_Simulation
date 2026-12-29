"""What the chat server asks AeroStator: the files of a project (owner 2026-12-23: every chat project is a project here, its files and
models stay here and are open to the people of that chat) and the state of its people.  Server to server, never from a browser; the
signature is ``chat_calls``.

    GET /api/integrations/chat/projects/{id}/files              documents and 3-D models the named person may see
    GET /api/integrations/chat/projects/{id}/files/{file_id}    the bytes; ``view=glb``: the 3-D view of a model
    POST /api/integrations/chat/people/status                   are these accounts still in order, and from when on do old sign-ins and
                                                                keys not count (``sign_on_people``; docs/OPENID_CONNECT.md)
    POST /api/integrations/chat/people/search                   suggestions while an administrator types (``chat_people``;
                                                                docs/CHAT_PEOPLE_SEARCH.md)
    POST /api/integrations/chat/letters                         the letter to somebody added to a project of the chat
    GET /api/integrations/chat/letters/template                 its text (``chat_letters``; docs/CHAT_LETTERS.md)
    POST /api/integrations/chat/translate                       one message in the language somebody reads in (``chat_translate``;
                                                                docs/CHAT_TRANSLATE.md)
    POST /api/integrations/chat/projects/activity               when the last message was written in the rooms of these projects: one of
                                                                them in use is not archived (``project_auto_archive``)
    POST /api/integrations/chat/projects/productions            which pages stand beside a room for this person: the project, and the
                                                                productions of its motors (``chat_productions``)
    POST /api/integrations/chat/projects/of-production          which of these projects a production belongs to: the link "Chat" on it

AeroStator decides per call, per person and per file, by the rules of the project page; the chat's own roles add nothing.  Closed here
in addition: price-restricted and archived files, for everybody.  A project answers only while an admin has linked it to the chat
(``PUT /api/admin/projects/{id}/chat``, default off) and it is not archived.  Contract: docs/CHAT_PROJECT_FILES.md.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List, Tuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from motor_ai_sim import chat_calls as CC, json_store
from motor_ai_sim.development import access, documents, project_model3d as PM, store

log = logging.getLogger(__name__)
PREFIX = "/api/integrations/chat"
router = APIRouter(prefix=PREFIX, tags=["chat-integration"], include_in_schema=False)

_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_DOC, _MODEL = "d-", "m-"
_MAX_PEOPLE = 200
#: 200 ids of 128 characters are about 26 KB
_MAX_BODY = 64 * 1024
_MAX_LETTER = 8 * 1024
_MAX_SEARCH = 4 * 1024
#: 17000 characters, each written as \uXXXX
_MAX_TRANSLATE = 128 * 1024


def _refusal(e: CC.Refused) -> JSONResponse:
    return JSONResponse({"error": e.code}, status_code=e.status, headers=_NO_STORE)


def _call(request: Request, allowed: Tuple[str, ...] = ()) -> Tuple[Dict[str, Any], str, Dict[str, str]]:
    """The signature, then the person and the agent of one GET -> (user, agent, the query)."""
    pairs = request.query_params.multi_items()
    q = dict(pairs)
    CC.verify(request.method, CC.target_of(request), request.headers, q.get("n", ""))
    if len(q) != len(pairs) or set(q) - {"person", "agent", "n", *allowed}:
        raise CC.Refused(422, "bad_request")
    agent = CC.clean_agent(q.get("agent"))
    return CC.person(q.get("person", "")), agent, q


def _project(user: Dict[str, Any], project_id: str) -> Dict[str, Any]:
    """The project when it is linked to the chat, not archived, and this person may open it; otherwise one and the same answer, after the
    same reads whatever the reason: neither the body nor the time tells a stranger that the project exists.  A visit of the customer
    counts before the state is read: a project archived because nobody opened it opens at the first press."""
    from motor_ai_sim import display_state as DS, project_auto_archive
    stored = store.get_project(project_id) or {}
    status = stored.get("status")
    try:
        project = access.project_for(user, project_id)[1]
    except HTTPException:
        project = None
    if project is not None and stored.get("chat_linked") is True:
        project_auto_archive.visit(user, project)
    shown = DS.effective("project", DS.object_key("project", project_id=project_id), status)["state"]
    if project is None or stored.get("chat_linked") is not True or status == "closed" or shown == "archived":
        raise CC.Refused(404, "no_project")
    return project


def _document_rows(user: Dict[str, Any], project: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Superseded is judged like on the page, over everything the person sees there; then the price-restricted rows go."""
    staff = access.is_engineer(user)
    rows = documents._visible(store.load_documents(project["id"]), staff, prices=access.sees_prices(user, project))
    old = {g["revision"] for g in documents.releases(project, rows)["groups"] if g["superseded"]}
    out = []
    for r in rows:
        if r.get("price_restricted"):
            continue
        superseded = documents._label(r) in old
        out.append({"id": _DOC + str(r["id"]), "kind": "document", "name": r.get("name"), "folder": r.get("folder"),
                    "revision": r.get("revision"), "size": r.get("size"), "sha256": r.get("sha256"), "uploaded_at": r.get("uploaded_at"),
                    "uploader": documents._public(r, False)["uploader"], "internal": bool(staff and r.get("internal")),
                    "current": not superseded, "superseded": superseded,
                    "download": staff or not superseded or documents.SUPERSEDED_SINGLE_DOWNLOAD, "view": False})
    return out


def _factory(user: Dict[str, Any]) -> bool:
    """The factory never sees the project's 3-D model (``project_model3d._context``)."""
    return str(user.get("role") or "").lower() == "oem"


def _model_rows(user: Dict[str, Any], project: Dict[str, Any]) -> List[Dict[str, Any]]:
    from motor_ai_sim.production import step_glb
    if _factory(user):
        return []
    staff = access.is_engineer(user)
    rows = PM.visible_rows(PM.load_rows(project["id"]), staff)
    if not rows:
        return []
    download, newest = PM._can_download(user, staff, project), PM.latest(rows)["id"]
    return [{"id": _MODEL + str(r["id"]), "kind": "model", "name": r.get("name"), "folder": None, "revision": r.get("revision"),
             "size": r.get("size"), "sha256": r.get("sha256"), "uploaded_at": r.get("uploaded_at"),
             "uploader": PM._public(r, False)["uploader"], "internal": bool(staff and not r.get("visible_to_customer")),
             "current": r["id"] == newest, "superseded": False, "download": download,
             "view": int(r.get("size") or 0) <= step_glb.MAX_STEP_BYTES} for r in rows]


@router.get("/projects/{project_id}/files")
def project_files(request: Request, project_id: str):
    try:
        user, agent, _q = _call(request)
        with CC.acting(user, agent):
            project = _project(user, project_id)
            files = _document_rows(user, project) + _model_rows(user, project)
    except CC.Refused as e:
        return _refusal(e)
    files.sort(key=lambda r: str(r["uploaded_at"] or ""), reverse=True)
    return JSONResponse({"project_id": project_id, "title": project.get("title"), "files": files}, headers=_NO_STORE)


#: refusals of the page's own code -> the code of this contract
_CODES = {403: "superseded", 404: "no_file", 413: "too_large", 503: "log_unavailable"}


def _refused(e: HTTPException) -> CC.Refused:
    if isinstance(e.detail, dict) and e.detail.get("code") == "nda_required":
        return CC.Refused(403, "nda_required")
    return CC.Refused(e.status_code, _CODES.get(e.status_code, "failed"))


def _glb(request: Request, user: Dict[str, Any], project_id: str, model_id: str, agent: str) -> Response:
    from motor_ai_sim.production import step_glb
    staff = access.is_engineer(user)
    row = PM._find(project_id, model_id, staff)
    path = PM._file_path(project_id, model_id)
    if path is None:
        raise HTTPException(status_code=404)
    if path.stat().st_size > step_glb.MAX_STEP_BYTES:
        raise HTTPException(status_code=413)
    PM._trace(request, user, project_id, row, "project_model3d_view", CC.trace(agent))
    gzipped = step_glb.wants_gzip(request.headers.get("accept-encoding"))
    try:
        body = step_glb.view_body(path, model_id, store.path_for(project_id) / PM.VIEW_CACHE_DIR,
                                  labels=staff or PM._names_shown(row), gzipped=gzipped)
    except step_glb.StepConversionError as e:
        raise CC.Refused(e.status, "view_failed") from e
    headers = {**_NO_STORE, "Vary": "Accept-Encoding", **({"Content-Encoding": "gzip"} if gzipped else {})}
    return Response(content=body, media_type="model/gltf-binary", headers=headers)


@router.get("/projects/{project_id}/files/{file_id}")
def project_file(request: Request, project_id: str, file_id: str):
    try:
        user, agent, q = _call(request, ("view",))
        view = q.get("view")
        if view not in (None, "glb"):
            raise CC.Refused(422, "bad_request")
        with CC.acting(user, agent):
            project = _project(user, project_id)
            staff = access.is_engineer(user)
            kind, key = file_id[:2], file_id[2:]
            if kind == _DOC and view is None:
                if any(r.get("id") == key and r.get("price_restricted") for r in store.load_documents(project_id)):
                    raise CC.Refused(404, "no_file")
                return documents.serve(request, user, project_id, project, staff, key, archived=False, extra=CC.trace(agent))
            if kind == _MODEL and not _factory(user):
                if view == "glb":
                    return _glb(request, user, project_id, key, agent)
                return PM.serve_step(request, user, project_id, staff, key, archived=False, extra=CC.trace(agent))
            raise CC.Refused(404, "no_file")
    except CC.Refused as e:
        return _refusal(e)
    except HTTPException as e:
        return _refusal(_refused(e))


def _body(raw: bytes) -> Dict[str, Any]:
    try:
        d = json.loads(raw)
    except (ValueError, RecursionError):                     # not JSON, or nested deeper than anybody means
        return {}
    return d if isinstance(d, dict) else {}


@router.post("/people/status")
async def people_status(request: Request):
    try:
        raw = await CC.read_body(request, _MAX_BODY)
        d = _body(raw)
        n, subs = d.get("n"), d.get("subs")
        CC.verify("POST", CC.target_of(request), request.headers, n if isinstance(n, str) else "", raw)
        if set(d) != {"n", "subs"} or not isinstance(subs, list) or len(subs) > _MAX_PEOPLE \
                or not all(isinstance(s, str) and 0 < len(s) <= 128 for s in subs):
            raise CC.Refused(422, "bad_request")
        return JSONResponse({"people": await run_in_threadpool(_status, subs)}, headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)


def _status(subs: list) -> Dict[str, Dict[str, Any]]:
    from motor_ai_sim import oauth, sign_on_people, users
    try:
        return sign_on_people.status("chat", subs)
    except (oauth.OAuthError, users.StoreUnavailable) as e:
        raise CC.Refused(503, "unavailable") from e


@router.post("/projects/activity")
async def projects_activity(request: Request):
    from motor_ai_sim import project_auto_archive as PAA
    try:
        raw = await CC.read_body(request, _MAX_BODY)
        d = _body(raw)
        n, rooms = d.get("n"), d.get("projects")
        CC.verify("POST", CC.target_of(request), request.headers, n if isinstance(n, str) else "", raw)
        if set(d) != {"n", "projects"} or not isinstance(rooms, dict) or len(rooms) > _MAX_PEOPLE:
            raise CC.Refused(422, "bad_request")
        times = {pid: PAA.parse_time(t) if isinstance(t, str) else None for pid, t in rooms.items()}
        if any(t is not None and times[pid] is None for pid, t in rooms.items()):
            raise CC.Refused(422, "bad_request")
        if not PAA.here():
            raise CC.Refused(503, "unavailable")
        await run_in_threadpool(PAA.chat_report, times)
        return JSONResponse({"ok": True}, headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)
    except (OSError, json_store.StoreUnreadable) as e:
        log.warning("activity of the chat rooms not kept (%s: %s)", type(e).__name__, e)
        return _refusal(CC.Refused(503, "unavailable"))


def _who(d: Dict[str, Any]) -> Tuple[str, str]:
    """The one of ``person`` and ``email`` that names the person of a call; the field and its value ("" = not usable)."""
    by = "person" if "person" in d else "email"
    who = d.get(by)
    return by, who if isinstance(who, str) and who.strip() and len(who) <= 254 else ""


def _name(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 128


async def _beside(request: Request, fields: set, good: Callable[[Dict[str, Any]], bool], read: Callable[[Dict[str, Any], Dict[str, Any]], Any]):
    """One signed question about the pages beside a room: ``fields`` besides the person and ``n``.  Independent of "Files in the chat"."""
    try:
        raw = await CC.read_body(request, _MAX_BODY)
        d = _body(raw)
        n, (by, who) = d.get("n"), _who(d)
        CC.verify("POST", CC.target_of(request), request.headers, n if isinstance(n, str) else "", raw)
        if set(d) != {"n", by, *fields} or not who or not good(d):
            raise CC.Refused(422, "bad_request")

        def answer() -> Any:
            return read(CC.person(who) if by == "person" else CC.person_at(who), d)
        return JSONResponse(await run_in_threadpool(answer), headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)


@router.post("/projects/productions")
async def project_productions(request: Request):
    from motor_ai_sim import chat_productions as P
    return await _beside(request, {"project"}, lambda d: _name(d["project"]), lambda user, d: P.pages(user, d["project"]))


@router.post("/projects/of-production")
async def project_of_production(request: Request):
    from motor_ai_sim import chat_productions as P
    return await _beside(request, {"die", "config", "projects"},
                         lambda d: _name(d["die"]) and _name(d["config"]) and isinstance(d["projects"], list) and len(d["projects"]) <= _MAX_PEOPLE
                         and all(_name(p) for p in d["projects"]),
                         lambda user, d: {"project": P.room_project(user, d["die"], d["config"], d["projects"])})


@router.post("/people/search")
async def people_search(request: Request):
    from motor_ai_sim import chat_people as P, users
    try:
        raw = await CC.read_body(request, _MAX_SEARCH)
        d = _body(raw)
        n, q = d.get("n"), d.get("q")
        by = "person" if "person" in d else "email"                # until the single sign-in is on, the chat knows only the address
        who = d.get(by)
        CC.verify("POST", CC.target_of(request), request.headers, n if isinstance(n, str) else "", raw)
        if set(d) != {"n", by, "q"} or not isinstance(who, str) or not who.strip() or len(who) > 254 \
                or not isinstance(q, str) or not q.strip() or len(q.strip()) > P.Q_MAX or not q.strip().isprintable():
            raise CC.Refused(422, "bad_request")
        key = f"{by}:{who.strip().lower()}"
        if P.PER_PERSON.blocked(key):
            return JSONResponse({"error": "too_many"}, status_code=429, headers={**_NO_STORE, "Retry-After": str(P.RETRY_S)})
        P.PER_PERSON.hit(key)
        return JSONResponse({"people": await run_in_threadpool(P.search, q.strip(), **{by: who})}, headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)
    except users.StoreUnavailable:
        return _refusal(CC.Refused(503, "unavailable"))


@router.post("/translate")
async def translate(request: Request):
    from motor_ai_sim import chat_translate as T
    try:
        raw = await CC.read_body(request, _MAX_TRANSLATE)
        d = _body(raw)
        n, text, to, about, names = d.get("n"), d.get("text"), d.get("to"), d.get("about", ""), d.get("names", [])
        CC.verify("POST", CC.target_of(request), request.headers, n if isinstance(n, str) else "", raw)
        if set(d) - {"about", "names"} != {"n", "text", "to"} or not isinstance(text, str) or not text.strip() or not isinstance(about, str) \
                or not isinstance(to, str) or to not in T.LANGUAGES or len(about) > T.ABOUT_MAX or not isinstance(names, list) \
                or len(names) > T.NAMES_MAX or not all(isinstance(x, str) and 0 < len(x) <= 80 and x.isprintable() for x in names):
            raise CC.Refused(422, "bad_request")
        if len(text) > T.TEXT_MAX:
            raise CC.Refused(422, "too_long")
        return JSONResponse(await run_in_threadpool(T.translate, text, to, about, names), headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)
    except T.Busy:
        return JSONResponse({"error": "too_many"}, status_code=429, headers={**_NO_STORE, "Retry-After": "2"})
    except T.Failed as e:
        return JSONResponse({"error": e.code, "usd": round(e.spent, 7)}, status_code=422 if e.code == "too_long" else 503, headers=_NO_STORE)


@router.get("/letters/template")
def letter_template(request: Request):
    from motor_ai_sim import chat_letters
    try:
        pairs = request.query_params.multi_items()
        CC.verify("GET", CC.target_of(request), request.headers, dict(pairs).get("n", ""))
        if [k for k, _v in pairs] != ["n"]:
            raise CC.Refused(422, "bad_request")
        return JSONResponse(chat_letters.template(), headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)


@router.post("/letters")
async def letter(request: Request):
    from motor_ai_sim import chat_letters
    try:
        raw = await CC.read_body(request, _MAX_LETTER)
        d = _body(raw)
        n = d.pop("n", None)
        CC.verify("POST", CC.target_of(request), request.headers, n if isinstance(n, str) else "", raw)
        return JSONResponse(await run_in_threadpool(chat_letters.send, d), headers=_NO_STORE)
    except CC.Refused as e:
        return _refusal(e)
    except chat_letters.Refused as e:
        wait = {"Retry-After": str(e.retry_after)} if e.retry_after else {}
        return JSONResponse({"error": e.code}, status_code=e.status, headers={**_NO_STORE, **wait})
