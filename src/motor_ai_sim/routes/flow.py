"""Flow and heat (CFD) of a catalogue motor (Simulations > Flow and heat).

``POST   /api/thermal/flow/plan``                   what a run would be: the values of the 2-D side, defaults, expected time and memory, problems, the runs of the motor
``POST   /api/thermal/flow/runs``                   start one
``GET    /api/thermal/flow/runs/{id}``              its progress
``POST   /api/thermal/flow/runs/{id}/cancel``       stop it
``GET    /api/thermal/flow/results/{id}``           one result beside what the application says today
``GET    /api/thermal/flow/results/{id}/files/{f}`` one picture of it
``DELETE /api/thermal/flow/results/{id}``

Staff only (``auth``).  Rights beyond that are those of the motor's 2-D results: a result of a motor the caller may not see is answered like one that does not
exist.  Nothing here writes into the catalogue or into the stored results of a duty.  The path lies under ``/api/thermal`` because that is the worker's.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from motor_ai_sim import jobs as _JOBS, workspace as _WSP
from motor_ai_sim.flow_runs import area as A, host as H, result as R, runs as RUNS, settings as S, store as ST, today as T

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/thermal/flow", tags=["flow"])
NOT_FOUND = "flow result not found"
RUN_NOT_FOUND = "flow run not found"


# ── rights ──

Motor = Tuple[str, str, Any, Dict[str, Any]]


def _motor(die: str, config: str, authorization: Optional[str]) -> Motor:
    """The gate of the 2-D results (``routes/motor_view``), with the configuration read through the cache of parsed files: the largest one takes seconds to parse."""
    from motor_ai_sim.routes import family
    die, config = family._check_name(die, "die"), family._check_name(config, "configuration")
    family._require_die_access(die, authorization, config)
    path = Path(str(family._cfg_file(die, config)))
    if not path.is_file():
        raise HTTPException(404, detail=f"configuration not found: {config}.yaml")
    return die, config, path, family._load_yaml(path, "configuration")


def _is_admin() -> bool:
    from motor_ai_sim.motor_access import catalog_access
    return bool(catalog_access(None).get("is_admin"))


def _look(belongs: Dict[str, Any], authorization: Optional[str]) -> Tuple[bool, Optional[Motor]]:
    """May the caller see what belongs to that motor, and the motor.  A motor that is not in the catalogue has no gate to ask: only an administrator sees its results."""
    die, config = str(belongs.get("die") or ""), str(belongs.get("configuration") or "")
    try:
        motor = _motor(die, config, authorization)
    except HTTPException:
        return _is_admin(), None
    return _shared(die, config), motor


def _may_see(belongs: Dict[str, Any], authorization: Optional[str]) -> bool:
    return _look(belongs, authorization)[0]


def _shared(die: str, config: str) -> bool:
    """The results lie in the shared store and are found by name: a motor of one's own workspace that has the name of a closed one must not open them."""
    from motor_ai_sim.motor_access import read_through_allowed
    return read_through_allowed(die, config)


def _builds(die: str, doc: Dict[str, Any]) -> Tuple[str, ...]:
    """The build of the motor as it stands now (every spelling, the stamp first)."""
    from motor_ai_sim.routes import family
    return tuple(family._build_sigs(family._die_doc_for_sig(die), doc))


def _outdated(result: Dict[str, Any], die: str, doc: Dict[str, Any]) -> Optional[bool]:
    """Was the motor changed after this run?  ``None`` = the result does not say on which build it was made."""
    build = result.get("build")
    return None if not build else build not in _builds(die, doc)


def _result(result_id: str, authorization: Optional[str]) -> Tuple[Dict[str, Any], Optional[Motor]]:
    try:
        doc = ST.open_result(result_id)
    except KeyError:
        raise HTTPException(404, detail=NOT_FOUND) from None
    seen, motor = _look(doc["belongs_to"], authorization)
    if not seen:
        raise HTTPException(404, detail=NOT_FOUND)
    return doc, motor


def _run(run_id: str, authorization: Optional[str]) -> Dict[str, Any]:
    st = RUNS.status(run_id)
    if st["status"] == "unknown" or not _may_see(st.get("belongs_to") or {}, authorization):
        raise HTTPException(404, detail=RUN_NOT_FOUND)
    return st


def _mine(st: Dict[str, Any]) -> bool:
    return _WSP.is_admin() or st.get("owner") == _JOBS.current_owner()


def _show(st: Dict[str, Any]) -> Dict[str, Any]:
    return {**{k: v for k, v in st.items() if k != "owner"}, "can_stop": _mine(st)}


# ── what a run would be ──

class PlanRequest(BaseModel):
    die: str
    config: str
    duty: str = ""
    #: only what was changed on the page; everything else comes from the duty
    settings: Dict[str, Any] = Field(default_factory=dict)


def _today(die: str, config: str, path: Any, doc: Dict[str, Any], duty: str, authorization: Optional[str]) -> Dict[str, Any]:
    try:
        return T.of_duty(die, config, path, doc, duty, authorization)
    except KeyError:
        raise HTTPException(404, detail="Duty not found") from None


def _plan(req: PlanRequest, authorization: Optional[str]) -> Dict[str, Any]:
    die, config, path, doc = _motor(req.die, req.config, authorization)
    duties = [str(d.get("name")) for d in doc.get("duties") or [] if isinstance(d, dict) and d.get("name")]
    duty = req.duty or (duties[0] if duties else "")
    today = _today(die, config, path, doc, duty, authorization)
    base = S.defaults(today)
    checked = S.validate(req.settings, base["values"])
    settings, problems, eng = checked["settings"], list(checked["problems"]), RUNS.engine()
    expected = None
    hints: List[Dict[str, Any]] = []
    if not _shared(die, config):
        problems.append(S.problem("motor", "own_motor", "flow runs are kept for motors of the shared catalogue"))
    if settings.get("coupled") is True and not next((d for d in doc.get("duties") or [] if isinstance(d, dict) and d.get("name") == duty), {}).get("current_arms"):
        problems.append(S.problem("coupled", "no_current", "the losses follow from the current, and this operating point has none"))
    if settings.get("coupled") is True and settings.get("air_speed_ms") == 0:
        problems.append(S.problem("coupled", "closed_gap", "losses and temperatures together can be calculated for open motors only so far: the heat of a closed one leaves through housing and mount"))
    if today.get("open") is False and isinstance(settings.get("air_speed_ms"), (int, float)) and settings["air_speed_ms"] > 0:
        problems.append(S.problem("air_speed_ms", "housed", "the motor is housed and the ends of its gap are closed: set the air speed to 0"))
    elif not checked["problems"]:                            # numbers, inside of what the fields take
        from motor_ai_sim.routes import family
        problems += A.problems(family._die_doc_for_sig(die), doc, settings, today)
        hints = A.hints(family._die_doc_for_sig(die), doc, settings)      # what is not forbidden, but should be known before it is ordered
    if not problems:
        problems += RUNS.not_delivered(settings, eng)
        measured = eng["measured"] + [m for m in (S.measured_of(d) for _i, d in ST.all_results()) if m]
        expected = S.estimate(settings, measured, (die, config))
    return {"die": die, "config": config, "duty": duty, "duties": duties, "today": today, "defaults": base["values"], "defaults_basis": base["basis"], "settings": settings, "problems": problems, "hints": hints,
            "engine": {k: v for k, v in eng.items() if k != "measured"}, "expected": expected, "limits": {k: list(v) for k, v in S.LIMITS.items()}, "_doc": doc}


@router.post("/plan")
def plan(req: PlanRequest, response: Response, authorization: str = Header(default=None)):
    response.headers["Cache-Control"] = "no-store"
    p = _plan(req, authorization)
    die, config, seen = p["die"], p["config"], _shared(p["die"], p["config"])
    runs = [_show(s) for s in RUNS.recent(die, config)] if seen else []          # first: it takes finished runs into the store, and their results belong into this answer
    results = [{**ST.row(i, d), "outdated": _outdated(d, die, p["_doc"])} for i, d in ST.of_motor(die, config)] if seen else []
    out = {k: v for k, v in p.items() if not k.startswith("_")} | {"results": results, "runs": runs, "ahead": RUNS.ahead(), "can_delete": _is_admin()}
    if _is_admin():
        out["broken"] = ST.broken()
    return out


# ── start, progress, stop ──

@router.post("/runs", status_code=202)
def start(req: PlanRequest, authorization: str = Header(default=None)):
    p = _plan(req, authorization)
    if p["problems"]:
        raise HTTPException(422, detail={"error": p["problems"][0]["text"], "problems": p["problems"]})
    from motor_ai_sim.routes import family
    target = {"die": p["die"], "config": p["config"], "duty": p["duty"]}
    # the motor travels with the order as it stands in the catalogue now; the solver writes nothing back
    spec = {"belongs_to": {"die": p["die"], "configuration": p["config"], "duty": p["duty"]}, "settings": p["settings"], "today": p["today"], "build": _builds(p["die"], p["_doc"])[0],
            "machine": {"die": family._die_doc_for_sig(p["die"]), "configuration": p["_doc"]}}
    if p["settings"].get("coupled"):
        spec["machine"]["cards"] = _cards(spec["machine"])
    try:
        run_id = RUNS.start(_plain(spec), _JOBS.current_owner(), p["engine"], p["expected"])
    except RUNS.Busy as e:
        raise HTTPException(409, detail=str(e)) from None
    except H.TooLarge as e:
        size, high = round(e.args[0] / 2 ** 20, 1), RUNS.MAX_ORDER / 2 ** 20
        why = S.problem("motor", "too_large", "nothing was ordered: with everything that is stored in this motor the order has %g MB, and at most %g MB are taken" % (size, high), size=size, high=high)
        raise HTTPException(422, detail={"error": why["text"], "problems": [why]}) from None
    if p["engine"]["kind"] == "command":
        def work() -> None:
            try:
                with _JOBS.admit(RUNS.KIND, priority=_JOBS.Priority.DUTY, run_id=run_id, target=target):
                    RUNS.carry_out(run_id)
                    if RUNS.status(run_id)["status"] == "cancelled":
                        raise _JOBS.JobCancelled(run_id)
            except _JOBS.JobCancelled:
                RUNS.not_started(run_id, "", cancelled=True)
            except Exception as e:                           # noqa: BLE001 - already in the run and in the job list
                log.warning("flow run %s: %s", run_id, e)
                RUNS.not_started(run_id, str(e), cancelled=False)
        _WSP.bind_thread(work, daemon=True, name="flow-run").start()
    return {"id": run_id, "expected": p["expected"]}


def _cards(machine: Any) -> Dict[str, str]:
    """The library cards that the motor names, as this server has them now, YAML text by file: the losses may be calculated on another computer whose copy of the library is older.
    They stay in the order; no answer of the page shows them."""
    import yaml
    from motor_ai_sim import bearings, materials
    libs = {"materials_library.yaml": materials._load(), "bearings_library.yaml": bearings._load()}
    out: Dict[str, Dict[str, Dict[Any, Any]]] = {f: {} for f in libs}
    todo, names = [machine], set()
    while todo:                                              # a bearing names its grease: the cards are looked through as well
        while todo:
            v = todo.pop()
            if isinstance(v, dict):
                todo += v.values()
            elif isinstance(v, (list, tuple)):
                todo += v
            elif isinstance(v, str):
                former = materials.legacy_magnet(v)          # "F52SH_150C" stands for the card F52SH
                names |= {v, materials.canonical_material_name(v), *(former[:1] if former else ())}
        for f, lib in libs.items():
            for section, cards in lib.items():
                for n in (set(cards) & names if isinstance(cards, dict) else ()):
                    if isinstance(cards[n], dict) and n not in out[f].get(section, {}):
                        out[f].setdefault(section, {})[n] = cards[n]
                        todo.append(cards[n])
    return {f: yaml.safe_dump(s, sort_keys=False, allow_unicode=True) for f, s in out.items() if s}


def _plain(v: Any) -> Any:
    """Catalogue documents as JSON (dates and other YAML types become text)."""
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v if v is None or isinstance(v, (str, int, float, bool)) else str(v)


@router.get("/runs/{run_id}")
def progress(run_id: str, response: Response, authorization: str = Header(default=None)):
    response.headers["Cache-Control"] = "no-store"
    return _show(_run(run_id, authorization))


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: str, authorization: str = Header(default=None)):
    st = _run(run_id, authorization)
    if not _mine(st):
        raise HTTPException(403, detail="that run belongs to another account")
    if st["status"] in RUNS.LIVE:
        RUNS.cancel(run_id)
        try:
            _JOBS.cancel_run(run_id)
        except _JOBS.NotOwner:                               # the job queue does not know the run (outside runner) or knows it under the administrator
            pass
    return _show(RUNS.status(run_id))


# ── the stored results ──

@router.get("/results/{result_id}")
def one(result_id: str, response: Response, authorization: str = Header(default=None)):
    response.headers["Cache-Control"] = "no-store"
    doc, motor = _result(result_id, authorization)
    today: Optional[Dict[str, Any]] = None
    outdated: Optional[bool] = None
    if motor is not None:                                    # else the motor is gone: the result stands alone
        die, config, path, cfg = motor
        outdated = _outdated(doc, die, cfg)
        try:
            today = T.of_duty(die, config, path, cfg, doc["belongs_to"]["duty"], authorization)
        except KeyError:
            pass                                             # its duty is gone
    return {**R.public(doc), "id": result_id, "today": today, "outdated": outdated, "bytes": ST.size(result_id)}


@router.get("/results/{result_id}/files/{name}")
def picture(result_id: str, name: str, request: Request, authorization: str = Header(default=None)):
    """A finished picture never changes, so the browser keeps it and asks only whether it still may see it."""
    doc, _seen = _result(result_id, authorization)
    if name not in R.files_of(doc):
        raise HTTPException(404, detail=NOT_FOUND)
    path = ST.folder(result_id) / name
    st = path.stat()
    headers = {"Cache-Control": "private, no-cache", "ETag": '"%x-%x"' % (st.st_mtime_ns, st.st_size)}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type="model/gltf-binary", headers=headers)


@router.delete("/results/{result_id}")
def remove(result_id: str, authorization: str = Header(default=None)):
    _result(result_id, authorization)
    ST.delete(result_id)
    return {"deleted": result_id}
