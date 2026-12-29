"""Validate assembly sources and turn viewer placements into CLI placements."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
MAX_DIRECT_PARTS, MAX_DEPTH, MAX_INSTANCES = 64, 16, 256


def digest(source_sha256: str, parts: list[dict]) -> str:
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(source_sha256.encode("ascii") + b"\0" + canonical).hexdigest()


def matrix(place: dict) -> list[list[float]]:
    """Use Three.js intrinsic XYZ order, with column vectors."""
    if not isinstance(place, dict) or set(place) != {"position_mm", "rotation_deg"}:
        raise ValueError("invalid assembly placement")
    p, r = place["position_mm"], place["rotation_deg"]
    try:
        valid = all(isinstance(v, list) and len(v) == 3 and all(not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x) for x in v) for v in (p, r))
    except (OverflowError, ValueError):
        valid = False
    if not valid:
        raise ValueError("invalid assembly placement")
    x, y, z = (math.radians(v) for v in r)
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return [[cy*cz, -cy*sz, sy, p[0]],
            [sx*sy*cz+cx*sz, -sx*sy*sz+cx*cz, -sx*cy, p[1]],
            [-cx*sy*cz+sx*sz, cx*sy*sz+sx*cz, cx*cy, p[2]], [0, 0, 0, 1]]


def multiply(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def axis_angle(m: list[list[float]]) -> tuple[list[float], float]:
    """Return a stable axis and angle, including identity and half turns."""
    trace = sum(m[i][i] for i in range(3))
    angle = math.acos(max(-1.0, min(1.0, (trace - 1) / 2)))
    if angle < 1e-8:
        return [0.0, 0.0, 1.0], 0.0
    if math.pi - angle < 1e-6:
        a = [math.sqrt(max(0.0, (m[i][i] + 1) / 2)) for i in range(3)]
        largest = max(range(3), key=lambda i: a[i])
        if a[largest] < 1e-8:
            raise ValueError("invalid assembly rotation")
        for i in range(3):
            if i != largest:
                a[i] = (m[i][largest] + m[largest][i]) / (4 * a[largest])
        skew = [m[2][1]-m[1][2], m[0][2]-m[2][0], m[1][0]-m[0][1]]
        if sum(a[i] * skew[i] for i in range(3)) < 0:
            a = [-v for v in a]
        norm = math.sqrt(sum(v*v for v in a))
        return [v/norm for v in a], angle
    a = [m[2][1]-m[1][2], m[0][2]-m[2][0], m[1][0]-m[0][1]]
    norm = math.sqrt(sum(v*v for v in a))
    return [v/norm for v in a], angle


def _read(models: Path, model: str, version: int) -> tuple[bytes, dict, Path]:
    if not isinstance(model, str) or not ID.fullmatch(model) or model in (".", "..") or not model.startswith("prj-") or type(version) is not int or not 1 <= version <= 9999:
        raise ValueError("invalid assembly reference")
    root = models.resolve()
    folder = models / model
    path = folder / f"v{version:04d}.sc"
    meta_path = folder / f"v{version:04d}.meta.json"
    if any(p.is_symlink() for p in (folder, path, meta_path)) or not path.is_file() or not meta_path.is_file() or not path.resolve().is_relative_to(root) or not meta_path.resolve().is_relative_to(root):
        raise ValueError("assembly source unavailable")
    raw = path.read_bytes()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(meta, dict) or not isinstance(meta.get("sha256"), str) or not HEX.fullmatch(meta["sha256"]) or hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("assembly source hash mismatch")
    parts = meta.get("parts", [])
    if not isinstance(parts, list) or len(parts) > MAX_DIRECT_PARTS:
        raise ValueError("invalid assembly parts")
    if "parts" in meta and meta.get("assembly_sha256") != digest(meta["sha256"], parts):
        raise ValueError("assembly digest mismatch")
    return raw, meta, path


def snapshot(models: Path, root_model: str, root_version: int, temp: Path) -> tuple[dict, list[dict]]:
    """Copy and verify each pinned source before the CLI reads it."""
    count = 0
    identity = matrix({"position_mm": [0, 0, 0], "rotation_deg": [0, 0, 0]})
    root_raw, root_meta, _ = _read(models, root_model, root_version)
    if "parts" not in root_meta:
        raise ValueError("version has no assembly parts")
    pins: list[dict] = []

    def visit(parts: list[dict], parent: list[list[float]], ancestors: set[str], depth: int) -> None:
        nonlocal count
        for ref in parts:
            if not isinstance(ref, dict) or set(ref) != {"project_id", "model_id", "version", "place"}:
                raise ValueError("invalid assembly reference")
            project, model, version = ref["project_id"], ref["model_id"], ref["version"]
            if not isinstance(project, str) or not ID.fullmatch(project) or project in (".", "..") or not isinstance(model, str) or model in ancestors or depth > MAX_DEPTH:
                raise ValueError("invalid assembly nesting")
            count += 1
            if count > MAX_INSTANCES:
                raise ValueError("too many assembly instances")
            transform = multiply(parent, matrix(ref["place"]))
            if any(not math.isfinite(v) for row in transform for v in row):
                raise ValueError("invalid assembly placement")
            raw, meta, _ = _read(models, model, version)
            model_path = models / model / "model.json"
            if model_path.is_symlink() or not model_path.is_file() or not model_path.resolve().is_relative_to(models.resolve()):
                raise ValueError("assembly model unavailable")
            model_row = json.loads(model_path.read_text(encoding="utf-8"))
            if not isinstance(model_row, dict) or model_row.get("id") != model or not isinstance(model_row.get("projects"), list) or project not in model_row["projects"]:
                raise ValueError("assembly project mismatch")
            index = len(pins)
            suffix = ".json" if raw.lstrip().startswith(b"{") else ".sc"
            local = temp / f"pin_{index:03d}{suffix}"
            local.write_bytes(raw)
            if hashlib.sha256(local.read_bytes()).hexdigest() != meta["sha256"]:
                raise ValueError("assembly snapshot hash mismatch")
            pins.append({"project_id": project, "model_id": model, "version": version,
                         "sha256": meta["sha256"], "assembly_sha256": meta.get("assembly_sha256"),
                         "path": local, "matrix": transform,
                         "title": model_row.get("title") if isinstance(model_row.get("title"), str) else "Model"})
            visit(meta.get("parts", []), transform, ancestors | {model}, depth + 1)

    visit(root_meta["parts"], identity, {root_model}, 1)
    return root_meta, pins
