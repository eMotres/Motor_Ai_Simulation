"""Routes of the file sets of circuit boards (``board_sets.py``).  Editors of the production only, reading and recording: the factory gets the files with its order."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from motor_ai_sim.production import access, board_params, board_sets as B, models, order as O, store
from motor_ai_sim.production import routes as R

router = APIRouter(prefix="/api/production", tags=["production"])


def _answer(die: str, config: str, part_id: str) -> dict:
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
    stale = models.stale_file_ids(docs)
    return {"roles": list(B.ROLES), "sets": [B.view(s, stale) for s in reversed(B.sets_of(die, config, part_id))], "files": B.candidates(die, config, part_id),
            "choices": board_params.choices()}


@router.get("/{die}/{config}/boards/{part_id}")
def get_board(request: Request, die: str, config: str, part_id: str):
    """The recorded sets of a board, newest (the current one) first, each variant with its warnings, and the files a new set can be made of."""
    access.require_editor_with_full_view(request, die, config)
    if not any(isinstance(p, dict) and p.get("id") == part_id for p in (store.load_file(die, config, "parts.json") or {}).get("parts", [])):
        raise HTTPException(status_code=404, detail="Part not found")
    return _answer(die, config, part_id)


@router.post("/{die}/{config}/boards/{part_id}/sets")
async def record_board_set(request: Request, die: str, config: str, part_id: str):
    """Record the set of one revision (``board_sets.record``); it becomes the current one.  Orders made before keep theirs."""
    user, _production = access.require_editor_with_full_view(request, die, config)
    try:
        body = await request.json()
    except ValueError:
        body = None
    try:
        made = await run_in_threadpool(B.record, die, config, part_id, R._email(user), body)
    except O.OrderError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})
    R._touch(die, config)
    return {"set_id": made["id"], **await run_in_threadpool(_answer, die, config, part_id)}
