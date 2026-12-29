"""Pin the experimental section source for one isolated calculation."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any


@dataclass
class _Run:
    motor_id: str
    model: Path
    model_sha256: str
    parameters: dict
    spec: dict
    cli: str | None
    failure: Exception | None = None
    normalized: dict | None = None


_CURRENT: ContextVar[_Run | None] = ContextVar("solidcraft_section_run", default=None)


def current() -> _Run | None:
    return _CURRENT.get()


def cache_token() -> str | None:
    """Source identity for readers with geometry caches; absent on the old path."""
    run = current()
    if run is None:
        return None
    data = [run.model_sha256, run.parameters, run.spec, run.cli]
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


@contextmanager
def section_run(model, parameters, spec, *, motor_id="trial", cli=None,
                purpose="comparison"):
    """Use SolidCraft in a server trial; errors stay fatal even if a reader catches them."""
    from .solidcraft_section import SectionError

    if purpose not in ("comparison", "trial"):
        raise SectionError("SolidCraft sections are not accepted for optimisation or production runs")
    if current() is not None:
        raise SectionError("a section source cannot change inside a run")
    path = Path(model).resolve()
    if not path.is_file():
        raise SectionError("SolidCraft section needs an existing model file")
    run = _Run(str(motor_id), path, hashlib.sha256(path.read_bytes()).hexdigest(),
               deepcopy(dict(parameters)), deepcopy(dict(spec)), cli)
    token = _CURRENT.set(run)
    try:
        yield run
        if run.failure is not None:
            raise SectionError("SolidCraft section run refused: %s" % run.failure) from run.failure
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != run.model_sha256:
            raise SectionError("the model changed before the section run completed")
    finally:
        _CURRENT.reset(token)


def dispatch(motor: Any, rotor_angle_deg: float):
    """Return None only when the experimental source has not been selected."""
    run = current()
    if run is None:
        return None
    from .solidcraft_section import SectionError, build_section

    try:
        if run.failure is not None:
            raise SectionError("SolidCraft section already failed in this run") from run.failure
        if hashlib.sha256(run.model.read_bytes()).hexdigest() != run.model_sha256:
            raise SectionError("the model changed during the section run")
        if run.normalized is None:
            mapper = getattr(motor, "_map_api_to_cadquery", None)
            run.normalized = deepcopy(mapper(run.parameters) if mapper else run.parameters)
        for name, value in run.normalized.items():
            if name not in motor.parameters or motor.parameters[name] != value:
                raise SectionError("configuration changed inside the section run: %s" % name)
        return build_section(motor, str(run.model), run.parameters, run.spec,
                             rotor_angle_deg=rotor_angle_deg, cli=run.cli)
    except Exception as error:
        run.failure = error
        if isinstance(error, SectionError):
            raise
        raise SectionError("SolidCraft section failed: %s" % error) from error


def read_selection(folder: Path) -> dict:
    """A per-model trial choice; missing means the present section."""
    path = Path(folder) / "section-source.json"
    if not path.exists():
        return {"source": "cadquery"}
    if path.is_symlink() or not path.resolve().is_relative_to(Path(folder).resolve()):
        raise ValueError("section choice escapes the model folder")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("source") not in ("cadquery", "solidcraft"):
        raise ValueError("invalid section source choice")
    if data["source"] == "solidcraft" and (
            not isinstance(data.get("version"), str) or not data["version"]
            or not isinstance(data.get("spec"), dict) or not data["spec"]
            or not isinstance(data.get("model_sha256"), str)
            or len(data["model_sha256"]) != 64):
        raise ValueError("SolidCraft section choice needs a version, hash and specification")
    return data


@contextmanager
def selected_run(folder, parameters, *, motor_id, cli=None, purpose="trial"):
    """Read an administrator's pinned choice for an isolated trial process."""
    from .solidcraft_section import SectionError

    folder = Path(folder).resolve()
    selection = read_selection(folder)
    if selection["source"] == "cadquery":
        if current() is not None:
            raise SectionError("a section source cannot change inside a run")
        yield None
        return
    name = selection.get("version", "")
    if not isinstance(name, str) or Path(name).name != name or not name:
        raise SectionError("SolidCraft section needs a pinned model version")
    path = (folder / name).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise SectionError("the pinned section model is missing")
    if hashlib.sha256(path.read_bytes()).hexdigest() != selection.get("model_sha256"):
        raise SectionError("the pinned section model changed; select it again")
    with section_run(path, parameters, selection["spec"], motor_id=motor_id,
                     cli=cli, purpose=purpose) as run:
        yield run
