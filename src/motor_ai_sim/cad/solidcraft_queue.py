"""The worker that makes the files (STEP, 3-D view) of the stored SolidCraft models.

There is no request file: a stored version without files IS the request.  The worker looks at the newest version of every model,
builds what is missing, one model at a time, and writes ``<out>/<model>/<version>/``:

  state.json      building | done | failed, with the reason in words; written before and after a build
  model.step, view.glb, manifest.json      only after a build that passed

One model may serve several configurations of a motor (``configs`` in its ``model.json``, see ``configs_of``): each of them has the same
three files and its own state in ``<out>/<model>/<version>/configs/<config>/``.  Other values in ``model.json`` ask for new files.

Before building views, the worker makes ``open.sc`` for each newest text design: the stored design with finished bodies, so the editor opens
without rebuilding on every step (``open.json`` records the source and artifact hashes). A missing or mismatched copy falls back to the
stored source. An identical earlier source can supply verified packed and view artifacts without another build.

It has its own image (``deploy/Dockerfile.solidcraft``), its own lock and its own folder.  The FreeCAD queue (``rebuild_queue``) is
not read, not written and never waits for it.  The models are only read.  A failed version is not tried again by itself: store a
better version, or ``retry``.

  python -m motor_ai_sim.cad.solidcraft_queue run  --models /models --out /out [--loop]
  python -m motor_ai_sim.cad.solidcraft_queue list --models /models --out /out
  python -m motor_ai_sim.cad.solidcraft_queue retry MODEL VERSION --models /models --out /out
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

from motor_ai_sim.cad import solidcraft as SC

#: a build of the largest model so far takes about 1 minute
BUILD_LIMIT_S = 900
#: a "building" older than this has no worker any more
LOST_AFTER_S = BUILD_LIMIT_S + 300
#: a build that takes its worker down (out of memory) does not go round for ever
MAX_INTERRUPTED = 3
POLL_S = 30
#: ``open.sc`` holds all bodies of the design (2 to 30 MB so far): only so many versions of a model keep it.  Six, because a link opens one
#: chosen version and two versions are compared (owner 2026-12-29); an older one is built in the reader's browser, which takes over a minute
KEEP_PACKED = 6
#: how many finished versions of a model keep their files (the models themselves are never touched)
KEEP = 5
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_VERSION = re.compile(r"v\d{4}\.sc")


_CONFIG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._+-]{0,126}[A-Za-z0-9_+-])?")
_PARAMETER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_VALUE = re.compile(r"-?\d{1,9}(?:\.\d{1,9})?(?: (?:mm|deg))?")


class Job(NamedTuple):
    model: str
    version: str
    config: str = ""                    # "" = the model as it is stored, for an entry with one configuration
    parameters: Dict[str, str] = {}


def configs_of(meta: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """The configurations one entry serves, with the parameter values of each; empty for an entry with one configuration.

    ``{"config": "L12", "configs": {"L12": {"motor_length": "12 mm"}, "L20": {"motor_length": "20 mm"}}}``: ``config`` is the one the
    stored model stands at.  ValueError where the entry is written wrongly: files of a wrong size are worse than none."""
    rows = meta.get("configs")
    if rows is None:
        return {}
    if not isinstance(rows, dict) or not rows or meta.get("config") not in rows:
        raise ValueError("configs must name every configuration, the one in config too")
    for name, values in rows.items():
        if not _CONFIG.fullmatch(name):
            raise ValueError("not the name of a configuration: %r" % name)
        if not isinstance(values, dict) or not values:
            raise ValueError("%s has no parameter values" % name)
        for key, value in values.items():
            if not _PARAMETER.fullmatch(key) or not isinstance(value, str) or not _VALUE.fullmatch(value):
                raise ValueError('%s: a parameter value is written like "motor_length": "20 mm"' % name)
    if len({tuple(sorted(v)) for v in rows.values()}) != 1:
        raise ValueError("every configuration gives the same parameters")
    return {name: dict(values) for name, values in rows.items()}


def folder(out: Path, model: str, version: str, config: str = "") -> Path:
    if not _MODEL.fullmatch(model) or model in (".", "..") or not _VERSION.fullmatch(version):
        raise ValueError("not the name of a stored version")
    if config and not _CONFIG.fullmatch(config):
        raise ValueError("not the name of a configuration")
    root = Path(out).resolve()
    d = Path(out) / model / version[:-3]
    target = d / "configs" / config if config else d
    if any(p.is_symlink() for p in (Path(out) / model, d, d / "configs", target)) or not target.resolve().is_relative_to(root):
        raise ValueError("output escapes worker folder")
    return target


def read_state(out: Path, model: str, version: str, config: str = "", parameters: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    """What is known about the files of one version, None where nobody has started; ``lost`` = its worker went away.

    Files made with other parameter values than ``parameters`` are not the files that were asked for: None."""
    try:
        rec = json.loads((folder(out, model, version, config) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("state") not in ("building", "done", "failed"):
        return None
    if (rec.get("parameters") or {}) != (parameters or {}):
        return None
    if rec["state"] == "building":
        try:
            old = time.time() - float(rec.get("started_at") or 0) > LOST_AFTER_S
        except (TypeError, ValueError):
            old = True
        if old:
            rec["state"] = "lost"
    return rec


def _write_state(out: Path, model: str, version: str, config: str = "", **rec: Any) -> Dict[str, Any]:
    d = folder(out, model, version, config)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / ".state.tmp"
    tmp.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / "state.json")
    return rec


def newest(models: Path, all_versions: bool = False) -> Iterator[Tuple[str, str]]:
    for d in sorted(Path(models).iterdir()) if Path(models).is_dir() else ():
        if d.is_dir() and not d.is_symlink() and _MODEL.fullmatch(d.name) and d.name not in (".", "..") and (d / "model.json").is_file() and not (d / "model.json").is_symlink():
            versions = sorted(f.name for f in d.iterdir() if _VERSION.fullmatch(f.name) and f.is_file() and not f.is_symlink())
            if versions:
                yield from ((d.name, v) for v in (versions if all_versions else versions[-1:]))


def wanted(models: Path, all_versions: bool = False) -> Iterator[Job]:
    """Everything there should be files of: the newest version of every model, once per configuration."""
    for model, version in newest(models, all_versions=all_versions):
        try:
            meta = json.loads((Path(models) / model / "model.json").read_text(encoding="utf-8"))
            configs = configs_of(meta if isinstance(meta, dict) else {})
        except (OSError, ValueError, TypeError) as e:           # the other models go on
            print("%s: model.json: %s" % (model, e), flush=True)
            continue
        if configs:
            yield from (Job(model, version, name, values) for name, values in configs.items())
        else:
            yield Job(model, version)


def assembly_sha_for(source: Path) -> Optional[str]:
    """The hash-bound pin snapshot for a stored version with at least one pinned part."""
    meta_path = source.with_suffix(".meta.json")
    if meta_path.is_symlink() or not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
        if not isinstance(meta, dict) or meta.get("sha256") != source_sha:
            return None
        parts = meta.get("parts")
        if not isinstance(parts, list) or not parts:
            return None
        canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(source_sha.encode("ascii") + b"\0" + canonical).hexdigest()
        return digest if meta.get("assembly_sha256") == digest else None
    except (OSError, ValueError, TypeError):
        return None


def _current_state(models: Path, out: Path, job: Job) -> Optional[Dict[str, Any]]:
    rec = read_state(out, *job)
    if rec is None or rec.get("state") != "done":
        return rec
    manifest_path = folder(out, job.model, job.version, job.config) / "manifest.json"
    if manifest_path.is_symlink():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return rec
    if not isinstance(manifest, dict) or manifest.get("state") != "empty":
        return rec
    try:
        source = _source(models, job.model, job.version)
        digest = assembly_sha_for(source)
        if (digest is not None and manifest.get("assembly_sha256") == digest
                and manifest.get("model_sha256") == hashlib.sha256(source.read_bytes()).hexdigest()
                and manifest.get("files") == {} and manifest.get("schema") == SC.FILES_SCHEMA
                and SC.same_program(manifest.get("program"))
                and manifest.get("parameters") == (job.parameters or {})):
            return rec
    except (OSError, ValueError, TypeError):
        pass
    return None


def todo(models: Path, out: Path, all_versions: bool = False) -> List[Job]:
    return [j for j in wanted(models, all_versions=all_versions) if (_current_state(models, out, j) or {}).get("state") not in ("done", "failed")]


def _only_worker(out: Path):
    """The lock of this folder, held as long as the file is open; None where another worker holds it."""
    import fcntl

    Path(out).mkdir(parents=True, exist_ok=True)
    fh = open(Path(out) / "worker.lock", "a")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _run(cmd: List[str], limit: float, env: Dict[str, str]) -> Tuple[Optional[int], str]:
    """``(exit code, output)``, the code None after the time limit.  The program runs as a child of the build: all of them are stopped."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         start_new_session=True, env=env, preexec_fn=lambda: os.nice(19))
    try:
        text = p.communicate(timeout=limit)[0]
        return p.returncode, text
    except BaseException as e:                                  # the time limit, or this worker is told to stop: nothing stays behind
        os.killpg(p.pid, signal.SIGKILL)
        text = p.communicate()[0]
        if isinstance(e, subprocess.TimeoutExpired):
            return None, text
        raise


def _reason(code: Optional[int], text: str, limit: float) -> str:
    last = (text or "").strip()[-1200:]
    if code is None:
        return "The build was stopped after %d minutes." % round(limit / 60)
    if code in (-9, 137):
        return "The build was stopped by the system, probably out of memory."
    return last or "The build ended with code %d and said nothing." % code


def _source(models: Path, model: str, version: str) -> Path:
    """The stored version, a plain file inside the models folder; ValueError for anything else."""
    source = Path(models) / model / version
    if (not _MODEL.fullmatch(model) or model in (".", "..") or not _VERSION.fullmatch(version)
            or (Path(models) / model).is_symlink() or source.is_symlink() or not source.is_file()
            or not source.resolve().is_relative_to(Path(models).resolve())):
        raise ValueError("source escapes models folder")
    return source


def _prior_folders(out: Path, model: str, version: str, config: str = "",
                   models: Optional[Path] = None, source_sha: str = "") -> Iterator[Path]:
    """Earlier versions of this model, in newest-first order."""
    parent = Path(out) / model
    current = version[:-3]
    if not parent.is_dir() or parent.is_symlink():
        return
    for candidate in sorted(parent.iterdir(), reverse=True):
        if not re.fullmatch(r"v\d{4}", candidate.name) or candidate.name >= current or candidate.is_symlink():
            continue
        if models is not None:
            try:
                previous_source = _source(models, model, candidate.name + ".sc")
                if hashlib.sha256(previous_source.read_bytes()).hexdigest() != source_sha:
                    continue
            except (OSError, ValueError):
                continue
        try:
            prior = folder(out, model, candidate.name + ".sc", config)
        except ValueError:
            continue
        if prior.is_dir() and not prior.is_symlink():
            yield prior


def _verified_file(path: Path, recorded: dict) -> bool:
    """Check both size and digest before reusing an artifact."""
    if not path.is_file() or path.is_symlink() or not isinstance(recorded, dict):
        return False
    try:
        size = recorded.get("bytes")
        digest = recorded.get("sha256")
        if (type(size) is not int or size < 0 or not isinstance(digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", digest) is None or path.stat().st_size != size):
            return False
        hashed = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                hashed.update(block)
        return hashed.hexdigest() == digest
    except OSError:
        return False


def _copy_verified(prior: Path, target: Path, records: dict[str, dict]) -> None:
    """Publish copies only after each temporary file matches its source."""
    target.mkdir(parents=True, exist_ok=True)
    staged = []
    try:
        for name, recorded in records.items():
            source = prior / name
            with tempfile.NamedTemporaryFile(prefix=".reuse-", suffix=".tmp", dir=target, delete=False) as held:
                temp = Path(held.name)
            staged.append((temp, target / name))
            shutil.copyfile(source, temp)
            if not _verified_file(temp, recorded):
                raise OSError("artifact changed during reuse")
        for temp, destination in staged:
            os.replace(temp, destination)
    finally:
        for temp, _ in staged:
            temp.unlink(missing_ok=True)


def _write_json_atomic(path: Path, record: dict) -> None:
    with tempfile.NamedTemporaryFile(prefix=".reuse-", suffix=".json", dir=path.parent, delete=False) as held:
        temporary = Path(held.name)
    try:
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

def _stored_assembly_sha(models: Optional[Path], model: str, version: str) -> Optional[str]:
    """The pin digest of a version that is on the disk; a version being saved is not there yet."""
    if models is None:
        return None
    try:
        return assembly_sha_for(_source(models, model, version))
    except (OSError, ValueError, TypeError, SC.SolidCraftError):
        return None


def _reuse_prior(out: Path, model: str, version: str, source_sha: str, config: str = "", parameters: Optional[Dict[str, str]] = None,
                 program: str = SC.PINNED_VERSION, models: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Copy verified artifacts from an earlier version with identical source bytes."""
    target = folder(out, model, version, config)
    expected_parameters = parameters or {}
    for old in _prior_folders(out, model, version, config, models, source_sha):
        try:
            if (old / "manifest.json").is_symlink() or (old / "state.json").is_symlink():
                continue
            manifest = json.loads((old / "manifest.json").read_text(encoding="utf-8"))
            state = json.loads((old / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if (not isinstance(manifest, dict) or not isinstance(state, dict) or state.get("state") != "done"
                or manifest.get("schema") != SC.FILES_SCHEMA or not SC.same_program(manifest.get("program"), program)
                or manifest.get("model_sha256") != source_sha
                or manifest.get("parameters") != expected_parameters
                or (state.get("parameters") or {}) != expected_parameters):
            continue
        records = manifest.get("files")
        empty = manifest.get("state") == "empty" and records == {}
        if empty:
            old_version = (old.parents[1].name if config else old.name) + ".sc"
            target_assembly_sha = _stored_assembly_sha(models, model, version)
            old_assembly_sha = _stored_assembly_sha(models, model, old_version)
            if (target_assembly_sha is None or old_assembly_sha is None
                    or manifest.get("assembly_sha256") != old_assembly_sha):
                continue
            copy_records = {}
        elif isinstance(records, dict) and all(_verified_file(old / name, records.get(name)) for name in ("model.step", "view.glb")):
            copy_records = {name: records[name] for name in ("model.step", "view.glb")}
        else:
            continue
        try:
            _copy_verified(old, target, copy_records)
            reused_manifest = {**manifest, **({"assembly_sha256": target_assembly_sha} if empty else {}),
                               "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                               "reused_from": old.parents[1].name if config else old.name}
            _write_json_atomic(target / "manifest.json", reused_manifest)
        except (OSError, ValueError):
            continue
        return _write_state(out, model, version, config, state="done", started_at=time.time(),
                            finished_at=time.time(), interrupted=0, message="reused identical source",
                            **({"parameters": expected_parameters} if expected_parameters else {}))
    return None


def build_one(models: Path, out: Path, model: str, version: str, config: str = "", parameters: Optional[Dict[str, str]] = None,
              cli: Optional[str] = None, limit: float = BUILD_LIMIT_S) -> Dict[str, Any]:
    source = _source(models, model, version)
    folder(out, model, version, config)
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    reused = _reuse_prior(out, model, version, source_sha, config, parameters, models=models)
    if reused is not None: return reused
    before = read_state(out, model, version, config, parameters) or {}
    cut = int(before.get("interrupted") or 0) + (1 if before.get("state") in ("building", "lost") else 0)
    base = dict(started_at=round(time.time(), 3), interrupted=cut, **({"parameters": parameters} if parameters else {}))
    if cut >= MAX_INTERRUPTED:
        return _write_state(out, model, version, config, **base, state="failed", finished_at=round(time.time(), 3),
                            message="The build was cut off %d times before it finished, probably out of memory." % cut)
    _write_state(out, model, version, config, **base, state="building", message="")
    work = Path(out) / ".work"                                  # on the disk: the meshes are some hundred MB, too much for a memory /tmp
    shutil.rmtree(work, ignore_errors=True)
    done = work / "files"
    try:
        (work / "tmp").mkdir(parents=True)
        cmd = [sys.executable, "-m", "motor_ai_sim.cad.solidcraft_build", str(source), str(done)]
        for name, value in (parameters or {}).items():
            cmd += ["--param", "%s=%s" % (name, value)]
        assembly_sha = assembly_sha_for(source)
        if assembly_sha is not None:
            cmd += ["--assembly-sha256", assembly_sha]
        code, text = _run(cmd + (["--cli", cli] if cli else []), limit, dict(os.environ, TMPDIR=str(work / "tmp")))
        if code or not (done / "manifest.json").is_file():
            return _write_state(out, model, version, config, **base, state="failed", finished_at=round(time.time(), 3), message=_reason(code, text, limit))
        try:
            manifest = json.loads((done / "manifest.json").read_text(encoding="utf-8"))
            if isinstance(manifest, dict) and manifest.get("state") == "empty":
                current_assembly_sha = assembly_sha_for(source)
                if (current_assembly_sha is None or manifest.get("assembly_sha256") != current_assembly_sha
                        or manifest.get("model_sha256") != hashlib.sha256(source.read_bytes()).hexdigest()
                        or manifest.get("schema") != SC.FILES_SCHEMA or not SC.same_program(manifest.get("program"))
                        or manifest.get("parameters") != (parameters or {}) or manifest.get("files") != {}
                        or {item.name for item in done.iterdir()} != {"manifest.json"}):
                    raise ValueError("empty manifest does not match stored pins")
        except (OSError, ValueError, TypeError) as error:
            return _write_state(out, model, version, config, **base, state="failed", finished_at=round(time.time(), 3),
                                message="The build manifest is invalid: %s" % error)
        d = folder(out, model, version, config)
        for f in sorted(done.iterdir(), key=lambda f: f.name == "manifest.json"):
            os.replace(f, d / f.name)
        return _write_state(out, model, version, config, **base, state="done", finished_at=round(time.time(), 3), message="")
    except SystemExit:                                          # `docker stop`: not a failure, the next worker starts this version again
        (folder(out, model, version, config) / "state.json").unlink(missing_ok=True)
        raise
    except OSError as e:
        return _write_state(out, model, version, config, **base, state="failed", finished_at=round(time.time(), 3), message="The files could not be written: %s" % e)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _pack_record(out: Path, model: str, version: str) -> Dict[str, Any]:
    return _artifact_record(out, model, version, "open")


def _artifact_record(out: Path, model: str, version: str, kind: str) -> Dict[str, Any]:
    try:
        rec = json.loads((folder(out, model, version) / (kind + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return rec if isinstance(rec, dict) else {}


def packed_file(out: Path, model: str, version: str, model_sha256: str, program: str) -> Optional[Tuple[Path, str, str]]:
    """``(open.sc, its sha256, the name in the design)`` made of exactly this stored design by the program the editor has, else None.  The caller compares the
    sha256 with the bytes it hands out."""
    try:
        d = folder(out, model, version)
    except ValueError:
        return None
    rec, path = _pack_record(out, model, version), d / "open.sc"
    if (rec.get("state") != "done" or rec.get("model_sha256") != model_sha256 or not SC.same_program(rec.get("program"), program)
            or not isinstance(rec.get("sha256"), str) or (d / "open.json").is_symlink() or path.is_symlink() or not path.is_file()):
        return None
    return path, rec["sha256"], str(rec.get("name") or "")


def packed_state(models: Path, out: Path, model: str, version: str) -> str:
    """``building`` while a packed copy of this version can still come, else ``failed``.  Ask it only where ``packed_file`` has none.

    Copies are made of the newest version alone, so a version that was overtaken before its copy was made never gets one."""
    rec = _pack_record(out, model, version)
    state = rec.get("state")
    if state == "building":
        at = rec.get("at")
        return "building" if isinstance(at, (int, float)) and time.time() - at < BUILD_LIMIT_S + 60 else "failed"
    if state:
        return "failed"
    folder_ = Path(models) / model
    stored = sorted(x.name for x in folder_.glob("v[0-9][0-9][0-9][0-9].sc")) if folder_.is_dir() else []
    return "building" if stored and stored[-1] == version and _is_text(folder_ / version) else "failed"


def _is_text(path: Path) -> bool:
    with open(path, "rb") as fh:
        return fh.read(64).lstrip()[:1] == b"{"


def to_pack(models: Path, out: Path) -> List[Tuple[str, str]]:
    """The newest versions without ``open.sc``.  An original file of the program is opened as it is: nothing is made of it."""
    return [(m, v) for m, v in newest(models)
            if _pack_record(out, m, v).get("state") not in ("done", "failed") and _is_text(Path(models) / m / v)]


def to_whole(models: Path, out: Path) -> List[Tuple[str, str]]:
    """Newest assembly versions needing their isolated whole.sc artifact."""
    rows = []
    for m, v in newest(models):
        meta = Path(models) / m / (v[:-3] + ".meta.json")
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            assembly = isinstance(data, dict) and "parts" in data
        except (OSError, ValueError, TypeError):
            assembly = False
        rec = _artifact_record(out, m, v, "whole")
        if assembly and (rec.get("state") not in ("done", "failed") or
                         rec.get("state") == "done" and rec.get("packing_revision") != SC.WHOLE_PACKING_REVISION):
            rows.append((m, v))
    return rows


def _reuse_open(out: Path, model: str, version: str, source_sha: str,
                program: str, models: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Publish an earlier verified packed source for the same design and CLI."""
    target = folder(out, model, version)
    for prior in _prior_folders(out, model, version, models=models, source_sha=source_sha):
        record_path = prior / "open.json"
        if record_path.is_symlink():
            continue
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if (not isinstance(record, dict) or record.get("state") != "done"
                or record.get("model_sha256") != source_sha or not SC.same_program(record.get("program"), program)
                or not _verified_file(prior / "open.sc", record)):
            continue
        try:
            _copy_verified(prior, target, {"open.sc": record})
            updated = {**record, "state": "done", "source_sha256": source_sha,
                       "message": "reused identical source", "at": round(time.time(), 3)}
            _write_json_atomic(target / "open.json", updated)
        except (OSError, ValueError):
            continue
        return updated
    return None


def reuse_saved_version(out: Path, model: str, version: str, source_sha: str) -> tuple[bool, bool]:
    """Reuse a saved source's prior packed and view artifacts before queue polling."""
    source_root = Path(out).parent / ("project_models" if Path(out).name == "project_files" else "models")
    model_folder = source_root / model
    # Each candidate is checked against its actual stored source bytes by
    # _prior_folders; historical metadata is not necessarily complete.
    try:
        packed = _reuse_open(out, model, version, source_sha, SC.PINNED_VERSION, model_folder.parent) is not None
    except (OSError, ValueError):
        packed = False
    try:
        view = _reuse_prior(out, model, version, source_sha, models=model_folder.parent) is not None
    except (OSError, ValueError):
        view = False
    model_record = model_folder / "model.json"
    try:
        if model_record.is_symlink():
            raise ValueError("model record is a link")
        meta = json.loads(model_record.read_text(encoding="utf-8"))
        configs = configs_of(meta)
    except (OSError, ValueError, TypeError):
        configs = {}
    for config, parameters in configs.items():
        try:
            view = _reuse_prior(out, model, version, source_sha, config, parameters,
                                models=model_folder.parent) is not None or view
        except (OSError, ValueError):
            continue
    return packed, view


def _prune_packed(current: Path, whole: bool) -> None:
    versions = sorted(x for x in current.parent.iterdir() if x.is_dir() and not x.is_symlink()
                      and re.fullmatch(r"v\d{4}", x.name))
    for old in versions[:-KEEP_PACKED]:
        for name in (("whole.json", "whole.sc") if whole else ("open.json", "open.sc")):
            (old / name).unlink(missing_ok=True)


def pack_one(models: Path, out: Path, model: str, version: str, cli: Optional[str] = None, limit: float = BUILD_LIMIT_S,
             whole: bool = False) -> Dict[str, Any]:
    source = _source(models, model, version)
    d = folder(out, model, version)
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    if not whole:
        reused = _reuse_open(out, model, version, source_sha, SC.PINNED_VERSION, models)
        if reused is not None:
            _prune_packed(d, whole=False)
            return reused
    kind = "whole" if whole else "open"
    before = _artifact_record(out, model, version, kind)
    cut = int(before.get("interrupted") or 0) + (1 if before.get("state") == "building" else 0)

    def write(state: str, message: str = "", **more: Any) -> Dict[str, Any]:
        rec = dict(more, state=state, message=message, interrupted=cut, at=round(time.time(), 3))
        d.mkdir(parents=True, exist_ok=True)
        state_name = "whole.json" if whole else "open.json"
        tmp = d / (".whole.tmp" if whole else ".open.tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, d / state_name)
        return rec

    if cut >= MAX_INTERRUPTED:
        return write("failed", "It was cut off %d times before it finished, probably out of memory." % cut)
    write("building")
    work = Path(out) / ".work"
    shutil.rmtree(work, ignore_errors=True)
    done = work / "files"
    try:
        (work / "tmp").mkdir(parents=True)
        cmd = [sys.executable, "-m", "motor_ai_sim.cad.solidcraft_build", str(source), str(done), "--packed"]
        if whole:
            cmd += ["--whole", "--models", str(models), "--root-model", model, "--root-version", version]
        code, text = _run(cmd + (["--cli", cli] if cli else []), limit, dict(os.environ, TMPDIR=str(work / "tmp")))
        record_name = "whole.json" if whole else "open.json"
        if code or not (done / record_name).is_file():
            return write("failed", _reason(code, text, limit))
        made = json.loads((done / record_name).read_text(encoding="utf-8"))
        os.replace(done / ("whole.sc" if whole else "open.sc"), d / ("whole.sc" if whole else "open.sc"))
        rec = write("done", **{k: v for k, v in made.items() if k not in ("state", "message", "interrupted", "at")})
    except SystemExit:                                          # `docker stop`: the next worker makes it
        (d / ("whole.json" if whole else "open.json")).unlink(missing_ok=True)
        raise
    except (OSError, ValueError) as e:
        return write("failed", "The file could not be written: %s" % e)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _prune_packed(d, whole)
    return rec


def prune(out: Path, model: str, keep: int = KEEP) -> List[str]:
    """Remove the made files of old versions; they can be made again from the stored version."""
    d = Path(out) / model
    old = sorted(x for x in d.iterdir() if x.is_dir() and not x.is_symlink() and re.fullmatch(r"v\d{4}", x.name))[:-keep]
    for x in old:
        shutil.rmtree(x, ignore_errors=True)
    return [x.name for x in old]


def one_pass(models: Path, out: Path, cli: Optional[str] = None, all_versions: bool = False) -> int:
    n = 0
    def pack_pending() -> None:
        # A newly stored source has priority even during an existing view backlog.
        for model, version in to_pack(models, out):
            try: pack_one(models, out, model, version, cli=cli)
            except OSError as e: print("%s %s open.sc: %s" % (model, version, e), flush=True)

    pack_pending()
    for job in todo(models, out, all_versions=all_versions):
        pack_pending()
        name = " ".join(x for x in job[:3] if x)
        try:
            rec = build_one(models, out, *job, cli=cli)
            if not all_versions:
                prune(out, job.model)
        except OSError as e:                                    # e.g. a full disk: said in the log, the other models go on
            print("%s: %s" % (name, e), flush=True)
            continue
        n += 1
        print("%s -> %s %s" % (name, rec["state"], rec["message"][:300]), flush=True)
    for model, version in to_whole(models, out):
        pack_pending()
        try:
            rec = pack_one(models, out, model, version, cli=cli, whole=True)
        except OSError as e:
            print("%s %s whole.sc: %s" % (model, version, e), flush=True)
            continue
        print("%s %s whole.sc -> %s %s" % (model, version, rec["state"], rec.get("message", "")[:300]), flush=True)
    return n


def _poll_seconds(value: str) -> int:
    """Accept a practical positive interval for one worker instance."""
    try:
        seconds = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("poll seconds must be an integer from 1 to 300") from None
    if not 1 <= seconds <= 300:
        raise argparse.ArgumentTypeError("poll seconds must be an integer from 1 to 300")
    return seconds


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Make the STEP and the 3-D view of the stored SolidCraft models.")
    ap.add_argument("action", choices=("run", "list", "retry"))
    ap.add_argument("version", nargs="*", help="retry: MODEL VERSION")
    ap.add_argument("--models", type=Path, default=Path(os.environ.get("SOLIDCRAFT_MODELS") or "/models"))
    ap.add_argument("--out", type=Path, default=Path(os.environ.get("SOLIDCRAFT_OUT") or "/out"))
    ap.add_argument("--loop", action="store_true", help="look again every %d s instead of one pass" % POLL_S)
    ap.add_argument("--poll-seconds", type=_poll_seconds, default=POLL_S, help="seconds between loop passes (default: %(default)s)")
    ap.add_argument("--cli")
    ap.add_argument("--all-versions", action="store_true")
    a = ap.parse_args(argv)
    if a.action == "list":
        for job in wanted(a.models, all_versions=a.all_versions):
            rec = read_state(a.out, *job) or dict(state="waiting", message="")
            print(" ".join([x for x in job[:3] if x] + [rec["state"], rec.get("message") or ""]))
        return 0
    if a.action == "retry":
        if len(a.version) != 2:
            ap.error("retry needs MODEL VERSION")
        d = folder(a.out, *a.version)
        for f in [d / "state.json", d / "open.json", d / "whole.json", *d.glob("configs/*/state.json")]:       # every configuration of this version
            f.unlink(missing_ok=True)
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    lock = _only_worker(a.out)
    if lock is None:
        print("another worker makes the files in %s" % a.out)
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        one_pass(a.models, a.out, cli=a.cli, all_versions=a.all_versions)
        if not a.loop:
            return 0
        time.sleep(a.poll_seconds)


if __name__ == "__main__":
    sys.exit(main())
