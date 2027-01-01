"""Bounded, content-checked animation sidecars; no numerical imports."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

MAX_BYTES = 3_000_000


def read_artifact(folder: Path, metadata: dict) -> bytes:
    path = folder / "process.json"
    if not metadata.get("available") or path.is_symlink() or not path.is_file():
        raise ValueError("Machining animation is unavailable for this result")
    if not 0 < path.stat().st_size < MAX_BYTES:
        raise ValueError("Machining animation exceeds the size limit")
    raw = path.read_bytes()
    if len(raw) != metadata.get("bytes") or hashlib.sha256(raw).hexdigest() != metadata.get("sha256"):
        raise ValueError("Machining animation does not match the part")
    payload = json.loads(raw)
    if payload.get("schema_version") != 1 or payload.get("is_nc_program") is not False:
        raise ValueError("Unsupported machining animation")
    return raw


def describe_artifact(folder: Path) -> dict:
    raw = (folder / "process.json").read_bytes()
    metadata = {"available": True, "schema_version": 1, "file": "process.json",
                "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    read_artifact(folder, metadata)
    return metadata


def copy_artifact(source: Path, destination: Path, part: dict) -> None:
    metadata = part.get("process", {})
    if not metadata.get("available"):
        return
    raw = read_artifact(source, metadata)
    temp = destination / "process.json.tmp"
    temp.write_bytes(raw)
    os.replace(temp, destination / "process.json")
