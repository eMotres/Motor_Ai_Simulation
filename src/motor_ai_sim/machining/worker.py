"""Serial FreeCAD machining worker with isolated, bounded part calculations.

Run with FreeCAD Python: ``python -m motor_ai_sim.machining.worker --once
--models DIR --files DIR --out DIR``. No CAD or numerical library is imported
until a job begins. Output is an immutable version tree with atomic JSON state.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Callable

from .material_groups import has_group
from .parts import normalize, part_id, propose
from .catalogue import snapshot as tool_snapshot, digest as tool_digest
from .storage import atomic_json, read_json, public_part
from .model_tools import apply_model_result

LIMIT_SECONDS = 900
LIMIT_BYTES = 4 * 1024**3
MAX_STEP_BYTES = 2 * 1024**3
VERSION = "machining-worker-4"
_FILE_HASH_CACHE: dict[Path, tuple[int, int, str]] = {}


def _load_replay_setups(folder: Path) -> list[dict]:
    """Reload temporary checker maps before final model-route replay."""
    import numpy as np
    from .checker.kernel import Dexel
    rows = read_json(folder / 'replay_setups.json')
    if not isinstance(rows, list) or not rows:
        raise ValueError('Retained checker setup maps are missing')
    setups = []
    for row in rows:
        name = row.get('height_file')
        if not isinstance(name, str) or Path(name).name != name:
            raise ValueError('Unsafe retained checker map name')
        height = np.load(folder / name, mmap_mode='r', allow_pickle=False)
        grid = Dexel(np.asarray(row['frame'], float), np.asarray(row['origin_mm'], float),
                     float(row['pitch_mm']), height,
                     float(row['top_mm']), float(row['bottom_mm']))
        setups.append({'id': row['id'], 'grid': grid, 'frame': row['frame'],
                       'direction': row.get('direction')})
    return setups


def _publish_final_route_replay(source_dir: Path | None, part_dir: Path,
                                payload: dict, catalogue: dict) -> None:
    """Publish replay only for the route selected after model tool selection."""
    from .process.build import build_process, write_process, route_signature
    from .process.artifact import describe_artifact, read_artifact
    signature = route_signature(payload)
    try:
        if source_dir is None:
            stored = json.loads(read_artifact(part_dir, payload.get('process') or {}))
            if stored.get('source_route_sha256') != signature:
                raise ValueError('Cached replay source route differs from final model tool selection')
        else:
            from .checker.freecad_adapter import load_geometry
            model_data, triangles, _face_ids = load_geometry(source_dir)
            replay = build_process(payload, read_json(source_dir / 'check.json'),
                                   _load_replay_setups(source_dir), model_data, catalogue,
                                   read_json(source_dir / 'rates.snapshot.json'), triangles=triangles)
            if replay.get('source_route_sha256') != signature:
                raise ValueError('Built replay source route differs from final model tool selection')
            write_process(part_dir / 'process.json', replay)
            payload['process'] = describe_artifact(part_dir)
            payload['process']['route_id'] = replay.get('route_id')
    except Exception as error:
        (part_dir / 'process.json').unlink(missing_ok=True)
        payload['process'] = {'available': False,
                              'reason': 'Final selected route replay unavailable: ' + str(error)[:400]}


@contextmanager
def worker_lock(out: Path):
    """One host process owns the entire model queue at a time."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / ".worker.lock"
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            if not stream.read(1):
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def canonical_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                              separators=(",", ":")).encode()).hexdigest()


def file_hash(path: Path) -> str:
    stat = path.stat()
    cached = _FILE_HASH_CACHE.get(path)
    signature = (stat.st_size, stat.st_mtime_ns)
    if cached and cached[:2] == signature:
        return cached[2]
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    after = path.stat()
    if (after.st_size, after.st_mtime_ns) != signature:
        raise RuntimeError(f"Source changed while hashing: {path.name}")
    result = digest.hexdigest()
    _FILE_HASH_CACHE[path] = (*signature, result)
    return result


def engine_hash() -> str:
    root = Path(__file__).parent
    files = [root / name for name in ("worker.py", "model_tools.py", "extract.py", "parts.py", "engine.py", "catalogue.py", "tool_catalogue.json", "tool_selection.py", "thread_tools.py")] + [
             *sorted((root / "planner").glob("*.py")),
             *sorted((root / "checker").glob("*.py")),
             *sorted((root / "process").glob("*.py"))]
    h = hashlib.sha256(VERSION.encode())
    for file in files:
        if file.is_file():
            h.update(file.relative_to(root).as_posix().encode())
            h.update(file_hash(file).encode())
    return h.hexdigest()


def rates_for(out: Path) -> dict:
    path = out / "rates.json"
    default = Path(__file__).with_name("default_rates.json")
    if not path.exists():
        try:
            atomic_json(path, json.loads(default.read_text(encoding="utf-8")))
        except FileExistsError:
            pass
    rates = read_json(path)
    if not isinstance(rates, dict) or not rates:
        raise ValueError("Machining rates are unavailable or invalid")
    return rates


def version_dirs(model: Path, files: Path, out: Path) -> list[tuple[str, bool]]:
    """Newest first, followed by requested or catalogue-stale stored versions."""
    import re
    sources = sorted(p.stem for p in model.glob("v[0-9][0-9][0-9][0-9].sc")
                     if p.is_file() and not p.is_symlink())
    if not sources:
        return []
    newest = sources[-1]
    requests = {p.name[8:] for p in (out / model.name).glob("request-v[0-9][0-9][0-9][0-9]")
                if p.is_file() and not p.is_symlink() and re.fullmatch(r"request-v\d{4}", p.name)}
    revision = tool_digest(tool_snapshot(out))
    stale = {v for v in sources if (out / model.name / v / 'result.json').is_file()
             and read_json(out / model.name / v / 'result.json', {}).get('catalogue_revision') != revision}
    return [(newest, newest in requests)] + [(v, v in requests) for v in reversed(sources)
                                            if v != newest and (v in requests or v in stale)]


def _child(request: Path, flag: str, deadline: int = LIMIT_SECONDS) -> int:
    def limit():
        if os.name == "posix":
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (LIMIT_BYTES, LIMIT_BYTES))
    kwargs = {"preexec_fn": limit} if os.name == "posix" else {}
    log_path = request.with_suffix(".log")
    usage_path = request.with_suffix(".usage.json")
    usage_path.unlink(missing_ok=True)
    started = time.monotonic()
    peak_bytes = 0
    child_env = os.environ.copy()
    for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
                     "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "BLIS_NUM_THREADS"):
        child_env[variable] = "1"
    with log_path.open("wb") as stream:
        child = subprocess.Popen([sys.executable, "-m", "motor_ai_sim.machining.worker", flag, str(request)],
                                 stdout=stream, stderr=subprocess.STDOUT, env=child_env, **kwargs)
        try:
            while child.poll() is None:
                used = _windows_private_bytes(child) if os.name == "nt" else _linux_peak_rss_bytes(getattr(child, "pid", 0))
                peak_bytes = max(peak_bytes, used)
                if time.monotonic() - started > deadline:
                    raise TimeoutError(f"Part calculation exceeded {deadline} seconds")
                if os.name == "nt" and used > LIMIT_BYTES:
                    raise MemoryError("Part calculation exceeded 4 GiB")
                time.sleep(.25)
        except BaseException as exc:
            child.kill()
            child.wait()
            exc.memory_bytes = peak_bytes
            raise
    if child.returncode:
        log_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        reason = next((line.strip() for line in reversed(log_lines) if line.strip() and
                       not line.lstrip().startswith(("File ", "Traceback ", "^"))), "part engine failed")
        exc = RuntimeError(reason[:800])
        exc.memory_bytes = max(peak_bytes, read_json(usage_path, {}).get("peak_memory_bytes", 0))
        raise exc
    return max(peak_bytes, read_json(usage_path, {}).get("peak_memory_bytes", 0))


def _linux_peak_rss_bytes(pid: int) -> int:
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
        for line in status.splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _windows_private_bytes(child: subprocess.Popen) -> int:
    """Read peak private committed bytes through the Windows process API."""
    import ctypes
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t)]
    info = Counters()
    info.cb = ctypes.sizeof(info)
    if ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(child._handle), ctypes.byref(info), info.cb):
        return int(info.PeakPagefileUsage)
    return 0


def run_part_job(request: Path) -> None:
    args = read_json(request)
    if not isinstance(args, dict):
        raise ValueError("Invalid part request")
    from .engine import build_candidate
    try:
        build_candidate(Path(args["step"]), Path(args["output"]), args["rates"],
                        config=args.get("config"), name=args["name"],
                        design_features=args.get("design_features") or [])
    finally:
        atomic_json(request.with_suffix(".usage.json"), {"peak_memory_bytes": _self_peak_memory_bytes()})


def _self_peak_memory_bytes() -> int:
    if os.name == "nt":
        class Current:
            _handle = __import__("ctypes").windll.kernel32.GetCurrentProcess()
        return _windows_private_bytes(Current())
    if os.name == "posix":
        import resource
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    return 0


def run_extract_job(request: Path) -> None:
    from .extract import design_document, extract_components
    args = read_json(request)
    document = design_document(Path(args["source"])) if args.get("source") else None
    rows = extract_components(Path(args["step"]), Path(args["output"]), document)
    atomic_json(Path(args["manifest"]), rows)


def _prior(out: Path, model_id: str, version: str, fingerprint: str) -> Path | None:
    root = out / model_id
    for candidate in sorted(root.glob("v[0-9][0-9][0-9][0-9]"), reverse=True):
        if candidate.name == version or candidate.is_symlink():
            continue
        summary = read_json(candidate / "result.json", {})
        generation = summary.get("generation")
        if not isinstance(generation, str) or not __import__("re").fullmatch(r"[0-9a-f]{32}", generation):
            continue
        for path in (candidate / "generations" / generation / "parts").glob("*/part.json"):
            row = read_json(path)
            if isinstance(row, dict) and row.get("fingerprint") == fingerprint and (path.parent / "scene.glb").is_file():
                return path.parent
    return None


def _selected(parts: dict, components: list[dict]) -> list[dict]:
    by_name = {c["name"]: c for c in components}
    selected = []
    for name, choice in parts.items():
        if not choice["machined"] or name not in by_name:
            continue
        component = dict(by_name[name])
        if not choice["material"]:
            component["material"] = "6061 aluminium"
            component["material_given"] = False
            component["material_assumed"] = "aluminium"
        else:
            component["material"] = choice["material"]
            component["material_given"] = True
            component.pop("material_assumed", None)
        selected.append(component)
    return selected


def _local_features(features: list[dict], component: dict) -> list[dict]:
    columns = component.get("rotation_matrix")
    offset = component.get("translation_mm")
    occurrence = component.get("occurrence_transform")
    if not (isinstance(occurrence, list) and len(occurrence) == 4 and
            all(isinstance(row, list) and len(row) == 4 for row in occurrence)):
        occurrence = None
    if not isinstance(columns, list) or len(columns) != 3 or not isinstance(offset, list):
        return features
    result = []
    for feature in features:
        item = dict(feature)
        if component.get("occurrence_count", 1) > 1 and occurrence is None:
            # A local feature cannot be placed against an arbitrary assembly
            # copy. Preserve its size/depth fact, but no guessed coordinates.
            for key in ("axis", "direction", "center", "origin", "point", "position", "face", "point_mm", "center_mm", "additional_faces"):
                item.pop(key, None)
            result.append(item)
            continue
        for key in ("axis", "direction", "center", "origin", "point", "position", "face", "point_mm", "center_mm"):
            value = item.get(key)
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                continue
            try:
                point = key in {"center", "origin", "point", "position", "face", "point_mm", "center_mm"}
                vector = [float(v) for v in value]
                if occurrence is not None:
                    # SolidCraft feature coordinates are component-local.
                    # Its row-vector occurrence matrix places them in the
                    # assembly before STEP centring and axis alignment.
                    vector = [sum(vector[j] * float(occurrence[j][i]) for j in range(3))
                              + (float(occurrence[3][i]) if point else 0.0)
                              for i in range(3)]
                if point:
                    vector = [vector[i] - float(offset[i]) for i in range(3)]
                item[key] = [sum(columns[j][i] * vector[j] for j in range(3)) for i in range(3)]
            except (TypeError, ValueError, IndexError):
                continue
        if isinstance(item.get("additional_faces"), list):
            item["additional_faces"] = [row["face"] for row in _local_features(
                [{"face": point} for point in item["additional_faces"]], component)]
        result.append(item)
    return result


def process_model(model: Path, files: Path, out: Path,
                  engine: Callable | None = None, *, version: str | None = None,
                  extractor: Callable | None = None, scratch_root: Path | None = None,
                  keep_work: bool = False) -> dict:
    """Process a source version; *engine* is the portable fake-engine test seam."""
    from .extract import design_components, design_document, design_features, match_components
    choices = version_dirs(model, files, out)
    target = version or (choices[0][0] if choices else None)
    if target is None or not any(v == target for v, _ in choices):
        return {"state": "waiting", "model_id": model.name}
    dest = out / model.name / target
    state_path = dest / "state.json"
    existing = read_json(state_path, {})
    source = model / (target + ".sc")
    step = files / model.name / target / "model.step"
    metadata = read_json(model / "model.json", {}) or {}
    configs = metadata.get("configs")
    if isinstance(configs, dict) and metadata.get("config") in configs:
        import re
        config = str(metadata["config"])
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._+-]{0,126}", config) or config in {".", ".."}:
            raise ValueError("Invalid model configuration")
        candidate = files / model.name / target / "configs" / config / "model.step"
        if candidate.is_file() and not candidate.is_symlink():
            step = candidate
    if not step.is_file():
        atomic_json(state_path, {"state": "waiting", "version": int(target[1:]), "reason": "STEP is being built"})
        return {"state": "waiting", "version": int(target[1:])}
    if source.is_symlink() or step.is_symlink():
        raise ValueError("Linked model sources are not accepted")
    source_sha = file_hash(source) if source.is_file() else None
    step_sha = file_hash(step)
    rates = rates_for(out)
    catalogue = tool_snapshot(out)
    catalogue_sha = tool_digest(catalogue)
    current_engine_sha = engine_hash()
    attempt_sha = canonical_hash({"source": source_sha, "step": step_sha,
                                  "rates": rates, "catalogue_sha256": catalogue_sha,
                                  "selection": normalize(read_json(out / model.name / "parts.json")),
                                  "engine": current_engine_sha})
    requested = (out / model.name / ("request-" + target)).is_file()
    if existing.get("state") in {"failed", "too_large", "no_parts"} and existing.get("attempt_sha256") == attempt_sha and not requested:
        if existing["state"] == "no_parts":
            previous = read_json(dest / "result.json", {})
            if previous.get("state") == "no_parts":
                return previous
        return {"state": existing["state"], "version": int(target[1:])}
    if existing.get("state") == "ready" and not (out / model.name / ("request-" + target)).exists():
        previous = read_json(dest / "result.json", {})
        saved = normalize(read_json(out / model.name / "parts.json"))
        rates = read_json(out / "rates.json")
        if (previous.get("selection_sha256") == canonical_hash(saved)
                and previous.get("rates_sha256") == canonical_hash(rates)
                and previous.get("catalogue_sha256") == catalogue_sha
                and previous.get("engine_sha256") == current_engine_sha
                and previous.get("source_sha256") == source_sha
                and previous.get("step_sha256") == step_sha):
            return previous
    atomic_json(state_path, {"state": "running", "version": int(target[1:]),
                             "attempt_sha256": attempt_sha, "started_at": time.time()})
    try:
        if not source.is_file() or source.is_symlink() or not step.is_file() or step.is_symlink():
            raise FileNotFoundError("Model source or STEP is not available")
        if step.stat().st_size > MAX_STEP_BYTES:
            atomic_json(state_path, {"state": "too_large", "version": int(target[1:]),
                                     "attempt_sha256": attempt_sha})
            (out / model.name / ("request-" + target)).unlink(missing_ok=True)
            return {"state": "too_large"}
        document = design_document(source)
        scratch_base = scratch_root or (out / ".work")
        scratch_base.mkdir(parents=True, exist_ok=True)
        scratch = scratch_base / (model.name + "-" + target + "-" + uuid.uuid4().hex)
        scratch.mkdir()
        try:
            if extractor:
                components = extractor(step, scratch / "extracted")
            else:
                manifest = scratch / "components.json"
                request = scratch / "extract-request.json"
                atomic_json(request, {"step": str(step), "source": str(source),
                                      "output": str(scratch / "extracted"), "manifest": str(manifest)})
                _child(request, "--extract-job")
                components = read_json(manifest)
            design_proposal = propose(design_components(document))
            if not isinstance(components, list) or (not components and design_proposal):
                raise ValueError("STEP contains no recognized one-solid components")
            components = match_components(components, document)
            selections_path = out / model.name / "parts.json"
            saved = normalize(read_json(selections_path))
            raw_proposal = propose(components)
            proposed = normalize(raw_proposal)
            selections = normalize({name: saved.get(name, choice) for name, choice in proposed.items()})
            if len(raw_proposal) != len(proposed) or len(selections) != len(proposed):
                raise ValueError("Component selection could not be represented safely")
            if selections != saved:
                atomic_json(selections_path, selections)
            attempt_sha = canonical_hash({"source": source_sha, "step": step_sha,
                                          "rates": rates, "catalogue_sha256": catalogue_sha, "selection": selections,
                                          "engine": current_engine_sha})
            atomic_json(state_path, {"state": "running", "version": int(target[1:]),
                                     "attempt_sha256": attempt_sha, "started_at": time.time()})
            selected = _selected(selections, components)
            generation = uuid.uuid4().hex
            result = {"model_id": model.name, "version": int(target[1:]), "state": "ready",
                      "source_sha256": source_sha, "step_sha256": step_sha,
                      "generation": generation,
                      "selection_sha256": canonical_hash(selections), "rates_sha256": canonical_hash(rates),
                      "catalogue_sha256": catalogue_sha, "catalogue_revision": catalogue_sha,
                      "catalogue_snapshot": catalogue,
                      "engine_sha256": current_engine_sha, "parts": []}
            published_parts = scratch / "published-parts"
            published_parts.mkdir()
            part_payloads = []
            process_sources = {}
            for component in selected:
                part_started = time.perf_counter()
                name = component["name"]
                key = part_id(name)
                features = _local_features(design_features(document, component["design_name"]), component)
                fingerprint = canonical_hash({"shape": component["shape_hash"], "material": component["material"],
                                              "features": features, "rates": rates, "catalogue_sha256": catalogue_sha, "engine": result["engine_sha256"]})
                part_dir = published_parts / key
                part_dir.mkdir(parents=True, exist_ok=True)
                summary = {"id": key, "name": name, "material": component["material"],
                           "material_given": component.get("material_given", True),
                           "machined": True, "state": "ready",
                           # The checker result is useful before the relatively
                           # expensive animation replay has finished.  Keep the
                           # readiness bit explicit so readers never infer it
                           # from the existence of part.json alone.
                           "process_ready": False}
                if not summary["material_given"]:
                    summary["material"] = ""
                    summary["material_assumed"] = "aluminium"
                memory_bytes = 0
                if not has_group(component["material"]):
                    # No cutting data for this material: a statement about this part,
                    # not a failed check of the model. Nothing is guessed.
                    reason = "unsupported material " + component["material"]
                    summary.update({"state": "failed", "unsupported_material": True, "issue_count": 0,
                                    "verdict": "could not be checked: " + reason, "error": reason,
                                    "calculation_seconds": 0.0, "memory_bytes": 0})
                    atomic_json(part_dir / "state.json", summary)
                    atomic_json(part_dir / "summary.json", summary)
                    result["parts"].append(summary)
                    continue
                try:
                    if component.get("solids") != 1:
                        raise ValueError("design component contains multiple distinct solids")
                    prior = _prior(out, model.name, target, fingerprint)
                    if prior:
                        payload = read_json(prior / "part.json")
                        process_sources[key] = None
                        shutil.copyfile(prior / "scene.glb", part_dir / "scene.glb.tmp")
                        os.replace(part_dir / "scene.glb.tmp", part_dir / "scene.glb")
                    else:
                        staging = scratch / (key + "-job")
                        process_sources[key] = staging
                        if engine:
                            payload = engine(Path(component["step"]), staging, rates,
                                             config={"material": component["material"], "catalogue": catalogue,
                                                     "defer_process": True}, name=name, design_features=features)
                        else:
                            request = scratch / (key + "-request.json")
                            atomic_json(request, {"step": component["step"], "output": str(staging), "rates": rates, "catalogue_sha256": catalogue_sha,
                                                  "config": {"material": component["material"], "catalogue": catalogue,
                                                             "defer_process": True}, "name": name, "design_features": features})
                            memory_bytes = _child(request, "--part-job")
                            payload = read_json(staging / "part.json")
                        if not isinstance(payload, dict) or not (staging / "scene.glb").is_file():
                            raise ValueError("Part engine did not produce both record and scene")
                        shutil.copyfile(staging / "scene.glb", part_dir / "scene.glb.tmp")
                        os.replace(part_dir / "scene.glb.tmp", part_dir / "scene.glb")
                    from .process.artifact import copy_artifact
                    copy_artifact(prior if prior else staging, part_dir, payload)
                    payload = dict(payload)
                    payload.update({"id": key, "name": name, "component_material": component["material"],
                                    "material_given": component.get("material_given", True),
                                    "material_assumed": component.get("material_assumed"),
                                    "model_id": model.name, "version": int(target[1:]),
                                    "catalogue_revision": catalogue_sha, "catalogue_snapshot": catalogue,
                                    "fingerprint": fingerprint, "shape_hash": component["shape_hash"],
                                    "local_translation_mm": component["translation_mm"]})
                    atomic_json(part_dir / "part.json", payload)
                    part_payloads.append(payload)
                    summary["verdict"] = payload.get("verdict", "could not be checked: the checker returned no verdict")
                    summary["issue_count"] = len(payload.get("issues", []))
                except Exception as exc:
                    summary.update({"state": "failed", "verdict": "could not be checked: " + str(exc)[:450], "error": str(exc)[:500]})
                    summary["issue_count"] = 0
                    memory_bytes = max(memory_bytes, getattr(exc, "memory_bytes", 0))
                    atomic_json(part_dir / "state.json", summary)
                summary["calculation_seconds"] = round(time.perf_counter() - part_started, 3)
                summary["memory_bytes"] = memory_bytes
                atomic_json(part_dir / "summary.json", summary)
                result["parts"].append(summary)
            apply_model_result(result, part_payloads, catalogue)
            for payload in part_payloads:
                part_dir = published_parts / payload["id"]
                if process_sources.get(payload["id"]) is None:
                    # Cached records need only signature validation, no calculation.
                    _publish_final_route_replay(None, part_dir, payload, catalogue)
                else:
                    payload['process'] = {'available': False, 'pending': True,
                                          'reason': 'Replay calculation pending'}
                atomic_json(part_dir / 'part.json', payload)
                atomic_json(part_dir / 'public.part.json', public_part(payload, False))
            result['replay_pending'] = any(p.get('process', {}).get('pending') for p in part_payloads)
            if not selected:
                result["state"] = "no_parts"
                result["error"] = "No machined components are selected"
            elif any(part["state"] != "ready" and not part.get("unsupported_material") for part in result["parts"]):
                result["state"] = "failed"
                result["error"] = "One or more parts could not be checked"
            # Compare against the accepted snapshot.  parts.json and rates.json may
            # have been created by this run while proposing the initial selection;
            # rereading them before this point used to report a false input change.
            accepted_rates_sha = result["rates_sha256"]
            accepted_selection_sha = result["selection_sha256"]
            if (file_hash(source) != source_sha or file_hash(step) != step_sha
                    or tool_digest(tool_snapshot(out)) != catalogue_sha
                    or canonical_hash(read_json(out / "rates.json")) != accepted_rates_sha
                    or canonical_hash(normalize(read_json(selections_path))) != accepted_selection_sha):
                raise RuntimeError("Machining inputs changed during the check; request the version again")
            newest_now = max((p.stem for p in model.glob("v[0-9][0-9][0-9][0-9].sc")), default=target)
            if target != newest_now and not (dest / "result.json").is_file() and not (out / model.name / ("request-" + target)).is_file():
                raise RuntimeError("A newer model version superseded this waiting check")
            result["result_sha256"] = canonical_hash({k: v for k, v in result.items() if k != "result_sha256"})
            generation_dir = dest / "generations" / generation
            generation_dir.parent.mkdir(parents=True, exist_ok=True)
            generation_dir.mkdir()
            os.replace(published_parts, generation_dir / "parts")
            # Publish the checker result first.  Replay is an optional,
            # append-only enrichment and must not hold the verdict hostage.
            # result.json is itself atomic_json, so clients see either the
            # complete pre-replay result or the complete final result.
            if result["state"] in {"ready", "no_parts"} or not (dest / "result.json").is_file():
                atomic_json(dest / "result.json", result)
            else:
                atomic_json(dest / "attempt.json", result)
            replay_started = time.perf_counter()
            replay_seconds = 0.0
            for payload in part_payloads:
                one_started = time.perf_counter()
                part_dir = generation_dir / "parts" / payload["id"]
                source_dir = process_sources.get(payload["id"])
                if source_dir is not None:
                    _publish_final_route_replay(source_dir, part_dir, payload, catalogue)
                atomic_json(part_dir / "part.json", payload)
                atomic_json(part_dir / "public.part.json", public_part(payload, False))
                summary = next((row for row in result['parts'] if row['id'] == payload['id']), None)
                if summary is not None:
                    summary['process_ready'] = bool(payload.get('process', {}).get('available'))
                    summary['replay_seconds'] = round(time.perf_counter() - one_started, 3)
                    summary['calculation_seconds'] = round(
                        summary['calculation_seconds'] + summary['replay_seconds'], 3)
                    atomic_json(part_dir / 'summary.json', summary)
                result['result_sha256'] = canonical_hash({k: v for k, v in result.items() if k != 'result_sha256'})
                atomic_json(dest / ('result.json' if result['state'] in {'ready', 'no_parts'}
                                    or not (dest / 'result.json').is_file() else 'attempt.json'), result)
            replay_seconds = round(time.perf_counter() - replay_started, 3)
            result["replay_seconds"] = replay_seconds
            result["replay_pending"] = False
            result["result_sha256"] = canonical_hash({k: v for k, v in result.items() if k != "result_sha256"})
            if result["state"] in {"ready", "no_parts"} or not (dest / "result.json").is_file():
                atomic_json(dest / "result.json", result)
            else:
                atomic_json(dest / "attempt.json", result)
        finally:
            if not keep_work:
                shutil.rmtree(scratch, ignore_errors=True)
        atomic_json(state_path, {"state": result["state"], "version": int(target[1:]),
                                 "attempt_sha256": attempt_sha,
                                 "result_sha256": result["result_sha256"]})
        (out / model.name / ("request-" + target)).unlink(missing_ok=True)
        return result
    except Exception as exc:
        atomic_json(state_path, {"state": "failed", "version": int(target[1:]),
                                 "attempt_sha256": attempt_sha, "error": str(exc)[:1000]})
        (out / model.name / ("request-" + target)).unlink(missing_ok=True)
        return {"state": "failed", "error": str(exc)}


def once(models: Path, files: Path, out: Path, engine: Callable | None = None,
         extractor: Callable | None = None, scratch_root: Path | None = None,
         keep_work: bool = False) -> list[dict]:
    results = []
    if not models.is_dir():
        return results
    for model in sorted(models.iterdir()):
        if not model.is_dir() or model.is_symlink() or not (model / "model.json").is_file():
            continue
        for version, _requested in version_dirs(model, files, out):
            try:
                results.append(process_model(model, files, out, engine, version=version, extractor=extractor,
                                             scratch_root=scratch_root, keep_work=keep_work))
            except Exception as exc:
                # Source I/O and metadata errors can occur before
                # process_model's per-version try block. Keep the queue alive.
                state = {"state": "failed", "version": int(version[1:]), "error": str(exc)[:1000]}
                atomic_json(out / model.name / version / "state.json", state)
                results.append(state)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--part-job", type=Path)
    parser.add_argument("--extract-job", type=Path)
    parser.add_argument("--models", type=Path)
    parser.add_argument("--files", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--keep-work", action="store_true", help="retain local scratch and child logs for diagnosis")
    parser.add_argument("--poll-seconds", type=int, default=15)
    args = parser.parse_args(argv)
    if args.part_job:
        run_part_job(args.part_job)
        return
    if args.extract_job:
        run_extract_job(args.extract_job)
        return
    if not args.models or not args.files or not args.out:
        parser.error("--models, --files and --out are required")
    with worker_lock(args.out):
        while True:
            once(args.models, args.files, args.out, scratch_root=args.scratch, keep_work=args.keep_work)
            if args.once:
                return
            time.sleep(max(2, args.poll_seconds))


if __name__ == "__main__":
    main()
