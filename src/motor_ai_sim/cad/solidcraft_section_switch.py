"""Pin the experimental section source for one isolated calculation.

A trial has a folder of its own, named in ``SOLIDCRAFT_SECTION_TRIAL`` before its
processes start.  The first section read there claims the folder for its source;
from then on every process of the trial gets that source or an error, so neither
a cache in memory nor one on disk can hand a section of one source to the other.
All threads of the process that started the run get the section of the model.
A child process is refused, and the run with it.  Without the variable nothing
here does anything and ``section_run`` does not start.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
from typing import Any

TRIAL_ENV = "SOLIDCRAFT_SECTION_TRIAL"
CLAIM = "section-source.claim"
FAILED = "section-source.failed"
TODAY = "cadquery"


@dataclass
class _Run:
    motor_id: str
    model: Path
    model_sha256: str
    parameters: dict
    spec: dict
    cli: str | None
    folder: Path
    failure: Exception | None = None
    normalized: dict | None = None
    pid: int = field(default_factory=os.getpid)

    def token(self) -> str:
        data = [self.model_sha256, self.parameters, self.spec, self.cli]
        return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


_RUN: _Run | None = None
_LOCK = threading.RLock()
#: The trial folder this process has read a section under; "" = outside a trial.
_SEEN: str | None = None
_HOOKED = False


def current() -> _Run | None:
    """The run of this process, in every thread; a forked child has none."""
    run = _RUN
    return run if run is not None and run.pid == os.getpid() else None


def _refuse(folder: Path, message: str):
    """Leave a note for the process that holds the run, which may not see the error."""
    from .solidcraft_section import SectionError

    try:
        (folder / FAILED).write_text(message, encoding="utf-8")
    except OSError:
        pass
    raise SectionError(message)


def _claim(folder: Path, source: str) -> None:
    global _SEEN
    if _SEEN is not None and _SEEN != str(folder):
        _refuse(folder, "a section was read before this trial; start it in a fresh process")
    try:
        with open(folder / CLAIM, "x", encoding="utf-8") as f:
            f.write(source)
    except FileExistsError:
        # Another process may be between creating and writing it: anything but the own source is refused.
        if (folder / CLAIM).read_text(encoding="utf-8") != source:
            _refuse(folder, "the trial folder belongs to another section source; "
                            "a child process or a second source needs a trial of its own")
    _SEEN = str(folder)


def _audit(event: str, args: tuple) -> None:
    """A Python child started without the trial variable would read today's section."""
    if event != "subprocess.Popen" or current() is None:
        return
    command, env = args[1], args[3]
    first = command if isinstance(command, (str, bytes, os.PathLike)) else (list(command) or [""])[0]
    if env is not None and TRIAL_ENV not in env and Path(os.fsdecode(first).split(" ")[0]).name.startswith("python"):
        run = current()
        try:
            _refuse(run.folder, "a child process was started outside the section trial")
        except Exception as error:
            run.failure = error
            raise


@contextmanager
def section_run(model, parameters, spec, *, motor_id="trial", cli=None,
                purpose="comparison"):
    """Use SolidCraft in a server trial; errors stay fatal even if a reader catches them."""
    global _RUN, _HOOKED
    from .solidcraft_section import SectionError
    from ..workspace import root

    if purpose not in ("comparison", "trial"):
        raise SectionError("SolidCraft sections are not accepted for optimisation or production runs")
    if not os.environ.get(TRIAL_ENV):
        raise SectionError("SolidCraft sections need an isolated trial process (%s)" % TRIAL_ENV)
    folder = Path(os.environ[TRIAL_ENV]).resolve()
    path = Path(model).resolve()
    if not path.is_file():
        raise SectionError("SolidCraft section needs an existing model file")
    run = _Run(str(motor_id), path, hashlib.sha256(path.read_bytes()).hexdigest(),
               deepcopy(dict(parameters)), deepcopy(dict(spec)), cli, folder)
    with _LOCK:
        if current() is not None:
            raise SectionError("a section source cannot change inside a run")
        work = Path(root()).resolve()
        if not folder.is_dir() or not work.is_relative_to(folder):
            raise SectionError("the calculation must keep its files in the trial folder")
        if (folder / FAILED).exists():
            raise SectionError("this trial already failed; use a new folder")
        if not (folder / CLAIM).exists() and any(work.glob(".*cache*")):
            raise SectionError("the trial folder holds results of an earlier calculation")
        _claim(folder, run.token())
        if not _HOOKED:
            sys.addaudithook(_audit)
            _HOOKED = True
        _RUN = run
    try:
        yield run
        if run.failure is None and (folder / FAILED).exists():
            run.failure = SectionError((folder / FAILED).read_text(encoding="utf-8"))
        if run.failure is not None:
            raise SectionError("SolidCraft section run refused: %s" % run.failure) from run.failure
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != run.model_sha256:
            raise SectionError("the model changed before the section run completed")
    finally:
        _RUN = None


def dispatch(motor: Any, rotor_angle_deg: float):
    """Return None only when the experimental source has not been selected."""
    global _SEEN
    run = current()
    if run is None:
        trial = os.environ.get(TRIAL_ENV)
        if trial:
            _claim(Path(trial).resolve(), TODAY)
        else:
            _SEEN = ""
        return None
    from .solidcraft_section import SectionError, build_section

    with _LOCK:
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
            run.failure = run.failure or error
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
