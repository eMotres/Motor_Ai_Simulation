"""Lossless compact path codec tests ."""
import base64
import math
import struct
import zlib

import pytest

from motor_ai_sim.machining.process.path_codec import STRIDE, decode_path, encode_path
from motor_ai_sim.machining.planner.path_time import time_path


FRAME = [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]]


def examples():
    return [
        {"kind": "line", "motion": "rapid", "level": 0,
         "start_mm": [0., 0., 5.], "end_mm": [5., 0., 5.]},
        {"kind": "line", "motion": "plunge", "level": 0,
         "start_mm": [5., 0., 5.], "end_mm": [5., 0., 0.]},
        {"kind": "line", "motion": "cut", "level": 0,
         "start_mm": [5., 0., 0.], "end_mm": [6., 0., 0.], "feed_factor": .8},
        {"kind": "arc", "motion": "cut", "level": 0,
         "start_mm": [6., 0., 0.], "end_mm": [6., 0., 0.],
         "center_xy_mm": [0., 0.], "sweep_rad": 2 * math.pi,
         "contact_radius_mm": 5.},
        {"kind": "helix", "motion": "cut", "level": 1,
         "start_mm": [6., 0., 0.], "end_mm": [6., 0., -2.],
         "center_xy_mm": [0., 0.], "sweep_rad": -4 * math.pi,
         "contact_radius_mm": 5.},
    ]


def fixture():
    path = examples()
    return path, time_path(path, 500., 100., 2000.)


def replace_binary(encoded, edit):
    raw = bytearray(zlib.decompress(base64.b64decode(encoded["data_base64"])))
    edit(raw)
    return dict(encoded, data_base64=base64.b64encode(zlib.compress(raw, 9)).decode("ascii"))


def test_lossless_geometry_timing_and_frame_roundtrip():
    path, timing = fixture()
    encoded = encode_path(path, timing, FRAME)
    decoded = decode_path(encoded)
    assert encoded["stride_bytes"] == STRIDE == 136
    assert decoded["primitives"] == path
    assert decoded["timing"] == {"total_minutes": timing["total_minutes"], "records": timing["records"]}
    assert decoded["frame"] == FRAME
    assert encode_path(decoded["primitives"], decoded["timing"], decoded["frame"]) == encoded


def test_count_length_and_nonfinite_data_are_bounded():
    path, timing = fixture()
    encoded = encode_path(path, timing, FRAME)
    with pytest.raises(ValueError, match="shape"):
        decode_path(dict(encoded, count=100_001))
    with pytest.raises(ValueError, match="length"):
        decode_path(dict(encoded, count=len(path) + 1))
    nan_path = replace_binary(encoded, lambda raw: struct.pack_into("<d", raw, 8, math.nan))
    with pytest.raises(ValueError, match="nonfinite"):
        decode_path(nan_path)
    with pytest.raises(ValueError, match="base64"):
        decode_path(dict(encoded, data_base64="?"))
    with pytest.raises(ValueError, match="base64"):
        decode_path(dict(encoded, data_base64="A" * 4_100_000))
    with pytest.raises(ValueError, match="timing"):
        decode_path(dict(encoded, timing=None))
    with pytest.raises(ValueError, match="mappings"):
        encode_path(path, {**timing, "records": [None, *timing["records"][1:]]}, FRAME)


def test_valid_noncanonical_zlib_level_decodes_the_same_values():
    path, timing = fixture()
    encoded = encode_path(path, timing, FRAME)
    raw = zlib.decompress(base64.b64decode(encoded["data_base64"]))
    alternative = dict(encoded, data_base64=base64.b64encode(zlib.compress(raw, 1)).decode("ascii"))
    assert alternative["data_base64"] != encoded["data_base64"]
    assert decode_path(alternative)["primitives"] == path


def test_invalid_timing_and_primitive_are_rejected_before_encoding():
    path, timing = fixture()
    broken = {**timing, "records": [dict(row) for row in timing["records"]]}
    broken["records"][1]["start_min"] += .1
    broken["records"][1]["end_min"] += .1
    with pytest.raises(ValueError, match="contiguous"):
        encode_path(path, broken, FRAME)
    bad_path = [dict(p) for p in path]
    bad_path[3]["sweep_rad"] = math.inf
    with pytest.raises(ValueError, match="finite"):
        encode_path(bad_path, timing, FRAME)

