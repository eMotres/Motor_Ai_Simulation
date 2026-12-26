"""The binary files the page draws from: a JSON head with the names and shapes, then plain little-endian float32 / uint32 numbers."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

MAGIC = b"STRF1\0\0\0"


def write(path: Path, arrays: list) -> None:
    """``arrays`` = ``[(name, values, "<f4" | "<u4"), ...]``."""
    head, blobs, at = [], [], 0
    for name, a, dt in arrays:
        b = np.ascontiguousarray(a, dtype=dt).tobytes()
        head.append({"name": name, "type": {"<f4": "f32", "<u4": "u32"}[dt], "shape": list(np.shape(a)), "at": at})
        blobs.append(b)
        at += len(b)
    js = json.dumps({"arrays": head}).encode()
    js += b" " * (-len(js) % 4)
    with open(path, "wb") as fh:
        fh.write(MAGIC + struct.pack("<II", len(js), at) + js)
        for b in blobs:
            fh.write(b)


def read(path: Path) -> dict:
    raw = Path(path).read_bytes()
    if raw[:8] != MAGIC:
        raise ValueError("not a field file")
    n, _ = struct.unpack("<II", raw[8:16])
    return {a["name"]: np.frombuffer(raw, "<f4" if a["type"] == "f32" else "<u4", int(np.prod(a["shape"])), 16 + n + a["at"]).reshape(a["shape"])
            for a in json.loads(raw[16:16 + n])["arrays"]}
