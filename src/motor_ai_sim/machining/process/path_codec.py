"""Lossless zlib/float64 codec for validated local primitive paths and timing.

Fixed 136-byte records keep all geometry and actual motion-time values without
rounding. The process stores this once; the viewer decodes it once at load.
"""
from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
import math
from numbers import Real
import struct
import zlib

from motor_ai_sim.machining.process.strategy_path import primitive_length_mm, validate_primitive

ENCODING = "zlib+path-records-v1"
STRIDE = 136
MAX_RECORDS = 100_000
MAX_COMPRESSED = 3_000_000  # codec decode safety cap; write_process enforces the full part's <3 MB budget
_FORMAT = struct.Struct("<BBBBI16d")
_KINDS = ("line", "arc", "helix")
_MOTIONS = ("cut", "rapid", "plunge")
_VALUES = ("start_x", "start_y", "start_z", "end_x", "end_y", "end_z",
           "center_x", "center_y", "sweep", "contact_radius", "feed_factor",
           "length", "feed", "minutes", "start_min", "end_min")


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be finite")
    return float(value)


def _frame(value):
    if not isinstance(value, (list, tuple)) and hasattr(value, "tolist"):
        value = value.tolist()
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("frame must be a 3x3 matrix")
    rows = []
    for row in value:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise ValueError("frame must be a 3x3 matrix")
        rows.append([_number(number, "frame component") for number in row])
    for i in range(3):
        for j in range(3):
            dot = sum(rows[i][k] * rows[j][k] for k in range(3))
            if abs(dot - (1 if i == j else 0)) > 1e-5:
                raise ValueError("frame is not orthonormal")
    return rows


def _record_values(primitive, timing, previous_end):
    if not isinstance(primitive, Mapping) or not isinstance(timing, Mapping):
        raise ValueError("primitive and timing record must be mappings")
    validate_primitive(primitive)
    kind, motion = primitive["kind"], primitive["motion"]
    level = primitive["level"]
    if level > 0xFFFFFFFF:
        raise ValueError("path level exceeds uint32")
    if timing.get("motion") != motion or timing.get("level") != level:
        raise ValueError("timing motion/level differs from primitive")
    start = [_number(v, "start_mm") for v in primitive["start_mm"]]
    end = [_number(v, "end_mm") for v in primitive["end_mm"]]
    if previous_end is not None and math.dist(previous_end, start) > 1e-6:
        raise ValueError("path primitives do not join")
    center = primitive.get("center_xy_mm", (0., 0.))
    sweep = primitive.get("sweep_rad", 0.)
    contact = primitive.get("contact_radius_mm", 0.)
    factor = primitive.get("feed_factor", 0.)
    flags = (1 if "contact_radius_mm" in primitive else 0) | (2 if "feed_factor" in primitive else 0)
    values = [*start, *end, *center, sweep, contact, factor,
              timing.get("length_mm"), timing.get("feed_mm_min"), timing.get("minutes"),
              timing.get("start_min"), timing.get("end_min")]
    values = [_number(v, name) for v, name in zip(values, _VALUES)]
    length, feed, minutes, start_min, end_min = values[-5:]
    if feed <= 0 or length < 0 or minutes < 0 or start_min < 0 or end_min < start_min:
        raise ValueError("timing fields must be positive and ordered")
    if abs(length - primitive_length_mm(primitive)) > max(1e-8, length * 1e-8):
        raise ValueError("timing length differs from path geometry")
    if abs((end_min - start_min) - minutes) > max(1e-9, minutes * 1e-9):
        raise ValueError("timing interval differs from duration")
    if abs(minutes - length / feed) > max(1e-9, minutes * 1e-9):
        raise ValueError("timing duration differs from length/feed")
    return (_KINDS.index(kind), _MOTIONS.index(motion), flags, level, values, end)


def encode_path(primitives, timing, frame):
    """Return compact schema suitable for one operation's `strategy_path`."""
    if not isinstance(primitives, (list, tuple)) or not 1 <= len(primitives) <= MAX_RECORDS:
        raise ValueError("bounded nonempty primitives required")
    records = timing.get("records") if isinstance(timing, dict) else None
    if not isinstance(records, (list, tuple)) or len(records) != len(primitives):
        raise ValueError("one timing record per primitive required")
    matrix = _frame(frame)
    total = _number(timing.get("total_minutes"), "total_minutes")
    raw = bytearray(len(primitives) * STRIDE)
    previous_end = None
    elapsed = 0.
    for index, (primitive, row) in enumerate(zip(primitives, records)):
        kind, motion, flags, level, values, previous_end = _record_values(primitive, row, previous_end)
        if abs(values[-2] - elapsed) > max(1e-9, elapsed * 1e-9):
            raise ValueError("timing intervals must be contiguous")
        elapsed = values[-1]
        _FORMAT.pack_into(raw, index * STRIDE, kind, motion, flags, 0, level, *values)
    if abs(elapsed - total) > max(1e-9, total * 1e-9):
        raise ValueError("total_minutes differs from final interval")
    compressed = zlib.compress(raw, 9)
    if len(compressed) > MAX_COMPRESSED:
        raise ValueError("compressed path exceeds codec safety limit")
    return {"schema_version": 1, "encoding": ENCODING, "count": len(primitives),
            "stride_bytes": STRIDE, "data_base64": base64.b64encode(compressed).decode("ascii"),
            "frame": matrix, "timing": {"total_minutes": total}}


def decode_path(encoded):
    """Bounded reference decoder; browser uses processPathCodec.ts."""
    if not isinstance(encoded, dict) or encoded.get("schema_version") != 1 or encoded.get("encoding") != ENCODING:
        raise ValueError("unsupported compact path encoding")
    count = encoded.get("count")
    if type(count) is not int or not 1 <= count <= MAX_RECORDS or encoded.get("stride_bytes") != STRIDE:
        raise ValueError("invalid compact path shape")
    matrix = _frame(encoded.get("frame"))
    text = encoded.get("data_base64")
    if not isinstance(text, str) or len(text) > ((MAX_COMPRESSED + 2) // 3) * 4 + 4:
        raise ValueError("invalid or oversized compact path base64")
    try:
        compressed = base64.b64decode(text, validate=True)
    except binascii.Error as exc:
        raise ValueError("invalid compact path base64") from exc
    if len(compressed) > MAX_COMPRESSED:
        raise ValueError("compressed path exceeds codec safety limit")
    expected = count * STRIDE
    inflater = zlib.decompressobj()
    raw = inflater.decompress(compressed, expected + 1)
    if len(raw) != expected or inflater.unconsumed_tail or not inflater.eof or inflater.unused_data:
        raise ValueError("decompressed path length mismatch")
    primitives = []
    records = []
    for index in range(count):
        kind, motion, flags, reserved, level, *values = _FORMAT.unpack_from(raw, index * STRIDE)
        if kind >= len(_KINDS) or motion >= len(_MOTIONS) or flags & ~3 or reserved:
            raise ValueError("invalid compact path header")
        if not all(map(math.isfinite, values)):
            raise ValueError("nonfinite compact path value")
        p = {"kind": _KINDS[kind], "motion": _MOTIONS[motion], "level": level,
             "start_mm": values[0:3], "end_mm": values[3:6]}
        if kind:
            p["center_xy_mm"] = values[6:8]
            p["sweep_rad"] = values[8]
        elif any(values[6:9]):
            raise ValueError("line carries circular geometry")
        if flags & 1:
            p["contact_radius_mm"] = values[9]
        elif values[9]:
            raise ValueError("unflagged contact radius")
        if flags & 2:
            p["feed_factor"] = values[10]
        elif values[10]:
            raise ValueError("unflagged feed factor")
        records.append({"motion": p["motion"], "level": level,
                        "length_mm": values[11], "feed_mm_min": values[12],
                        "minutes": values[13], "start_min": values[14], "end_min": values[15]})
        primitives.append(p)
    timing = encoded.get("timing")
    if not isinstance(timing, dict):
        raise ValueError("compact path timing header is missing")
    total = _number(timing.get("total_minutes"), "total_minutes")
    previous_end = None
    elapsed = 0.
    for primitive, row in zip(primitives, records):
        _, _, _, _, values, previous_end = _record_values(primitive, row, previous_end)
        if abs(values[-2] - elapsed) > max(1e-9, elapsed * 1e-9):
            raise ValueError("timing intervals must be contiguous")
        elapsed = values[-1]
    if abs(elapsed - total) > max(1e-9, total * 1e-9):
        raise ValueError("total_minutes differs from final interval")
    return {"schema_version": 1, "primitives": primitives,
            "timing": {"total_minutes": total,
                       "records": records}, "frame": matrix}
