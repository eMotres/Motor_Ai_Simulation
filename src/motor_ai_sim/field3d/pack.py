"""Arrays for the browser: one binary block, "F3D1" (the reader is ``web/src/modules/viewer3d/internal/fieldVolumePack.ts``).

    4 bytes "F3D1" | u32 length of the head | JSON head | zeros up to a multiple of 8 | the arrays, each starting at a multiple of 8

``head.arrays[name] = {dtype, shape, offset}``.  Lengths leave in mm, everything else in SI; fields as float32.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

import numpy as np

from .run_format import COIL_VECTORS, VECTORS, Run, finite

_TYPES = {"f4": np.float32, "f8": np.float64, "i4": np.int32, "u4": np.uint32, "i2": np.int16, "u1": np.uint8}
MM = 1e3
#: above this number of cells one value per cell travels instead of one per corner (six per prism): the smooth picture is then averaged in the browser
CORNERS_MAX_CELLS = 400_000


def pack(head: Mapping[str, Any], arrays: Mapping[str, np.ndarray]) -> bytes:
    table: Dict[str, Any] = {}
    off = 0
    flat = {}
    for k, a in arrays.items():
        a = np.ascontiguousarray(a)
        kind = next((n for n, t in _TYPES.items() if a.dtype == t), None)
        if kind is None:
            raise ValueError("array %s: type %s cannot travel" % (k, a.dtype))
        table[k] = {"dtype": kind, "shape": list(a.shape), "offset": off}
        flat[k] = a
        off = -(-(off + a.nbytes) // 8) * 8
    text = json.dumps(finite({**head, "arrays": table}), ensure_ascii=False).encode("utf-8")
    base = -(-(8 + len(text)) // 8) * 8
    out = bytearray(base + off)
    out[0:4], out[4:8], out[8:8 + len(text)] = b"F3D1", len(text).to_bytes(4, "little"), text
    for k, a in flat.items():
        at = base + table[k]["offset"]
        out[at:at + a.nbytes] = a.astype(a.dtype.newbyteorder("<"), copy=False).tobytes()
    return bytes(out)


def unpack(block: bytes) -> Dict[str, Any]:
    if block[:4] != b"F3D1":
        raise ValueError("not a 3-D field block")
    n = int.from_bytes(block[4:8], "little")
    head = json.loads(block[8:8 + n].decode("utf-8"))
    base = -(-(8 + n) // 8) * 8
    arrays = {k: np.frombuffer(block, dtype=_TYPES[a["dtype"]], count=int(np.prod(a["shape"])), offset=base + a["offset"]).reshape(a["shape"])
              for k, a in head["arrays"].items()}
    return {"head": head, "arrays": arrays}


def mesh_block(run: Run) -> bytes:
    m = run.mesh()
    head = {"kind": run.doc["mesh"]["kind"], "regions": run.doc["regions"], "symmetry": run.doc["symmetry"]}
    if head["kind"] == "prism":
        return pack(head, {"p2": (m["p2"] * MM).astype("f4"), "t2": m["t2"].astype("i4"), "z": (m["z"] * MM).astype("f4"), "material": m["material"].astype("i2")})
    return pack(head, {"p": (m["p"] * MM).astype("f4"), "t": m["t"].astype("i4"), "cell_region": m["cell_region"].astype("i2")})


#: part numbers of the winding body begin here: the mesh has its own
COIL_ID = 64


def coil_block(run: Run) -> Optional[bytes]:
    """The copper as six-sided pieces: every coil of the solved sector with both its ends, the other sectors as copies.

    One part per phase.  The half-length mirror does not apply: the body of a coil is whole.  ``faces``, one number per piece: the faces on the surface of a strip,
    bit 0 to 5 as in :meth:`run_format.RunWriter.coil`; the others lie between two pieces of the same strip.  A run from before them has none."""
    if not run.has_coil():
        return None
    body = run.coil()
    x = body["x"]
    coils = run.doc["coils"]
    phases = sorted({c["phase"] for c in coils})
    parts, regs = [], []
    for c in coils:
        a = np.radians(float(c["rot_deg"]))
        ca, sa = np.cos(a), np.sin(a)
        parts.append(np.stack([ca * x[0] - sa * x[1], sa * x[0] + ca * x[1], x[2]]))
        regs.append(np.full(x.shape[2], COIL_ID + phases.index(c["phase"]), np.int16))
    sym = dict(run.doc["symmetry"])
    sym["half_length"] = False
    sym["copies"] = [c for c in sym["copies"] if not c["mirror_z"]]
    head = {"kind": "hex", "regions": [{"id": COIL_ID + i, "name": "coil_%s" % p, "kind": "coil", "phase": p} for i, p in enumerate(phases)], "symmetry": sym}
    return pack(head, {"x": (np.concatenate(parts, axis=2) * MM).astype("f4"), "cell_region": np.concatenate(regs),
                       **({"faces": np.tile(body["faces"].astype("u1"), len(coils))} if "faces" in body else {})})


def field_block(run: Run, state: int, name: str) -> bytes:
    """One field of one rotor angle: ``data`` (3, E[, corners]) or (E[, corners]); the corner values are chosen when they exist and the mesh is not too large."""
    have = run.fields(state)
    if name not in have:
        raise KeyError(name)
    corner = name + "_corner" in have and int(run.doc["mesh"].get("cells") or 0) <= CORNERS_MAX_CELLS
    a = run.field(state, name + "_corner" if corner else name).astype("f4")
    vector = name in VECTORS or name in COIL_VECTORS
    if name.startswith("coil_"):
        a = a.reshape((3, -1) if vector else -1)                                    # coil after coil, like the pieces of ``coil_block``
    return pack({"name": name, "comps": 3 if vector else 1, "location": "corner" if corner else "cell", "state": state}, {"data": a})
