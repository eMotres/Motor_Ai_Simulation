import base64
import hashlib
import zlib

import numpy as np

from motor_ai_sim.machining.process.paths import milling_path


def _grid(rows=5, cols=9):
    return {"frame": np.eye(3), "origin": np.asarray([0., 0.]),
            "pitch": 1., "top": 12., "bottom": 0.}


def _assert_segments_safe(path, tip, safe_height):
    def envelope(x, y):
        i0, i1 = int(np.floor(x)), int(np.ceil(x))
        j0, j1 = int(np.floor(y)), int(np.ceil(y))
        values = [tip[j, i] for j in set((j0, j1)) for i in set((i0, i1))
                  if 0 <= j < tip.shape[0] and 0 <= i < tip.shape[1]]
        return max(values) if values else -np.inf

    for left, right in zip(path, path[1:]):
        for fraction in np.linspace(0., 1., 9):
            x = left["x"] + (right["x"] - left["x"]) * fraction
            y = left["y"] + (right["y"] - left["y"]) * fraction
            z = left["z"] + (right["z"] - left["z"]) * fraction
            if left["kind"] == right["kind"] == "rapid":
                assert z >= safe_height - 1e-8
            else:
                assert z >= envelope(x, y) - 1e-8


def test_rough_path_uses_source_ae_ap_safe_ramps_and_safe_links():
    tip = np.full((5, 9), 2., dtype=float)
    tip[2, 4] = 8.  # a local peak that approaches must not cross
    result = milling_path(tip, _grid(),
                          {"stage": "rough", "ae_mm": 2., "ap_mm": 4.},
                          start_tick=100, end_tick=1000)
    spec = result["path_spec"]
    assert spec["source_ae_mm"] == 2.
    assert spec["source_row_stride"] == 2
    assert spec["primary_rows"] == [0, 2, 4]
    assert spec["cleanup_rows"] == [1, 3]
    assert spec["step_down_mm"] == 4.
    assert result["nlevels"] == 4
    assert result["order"].shape == tip.shape
    assert np.unique(result["order"]).size == tip.size
    path = result["path"]
    assert path and all(path[i]["tick"] <= path[i + 1]["tick"] for i in range(len(path) - 1))
    assert len(path) <= 400
    safe = spec["safe_link_height_mm"]
    assert all(point["z"] >= safe - 1e-8 for point in path if point["kind"] == "rapid")
    _assert_segments_safe(path, tip, safe)
    for point in path:
        if point["kind"] != "cut":
            continue
        col = int(round(point["x"]))
        row = int(round(point["y"]))
        if 0 <= row < tip.shape[0] and 0 <= col < tip.shape[1]:
            assert tip[row, col] <= point["z"] + 1e-8
    assert spec["tip_map"]["encoding"] == "zlib+float32le"
    assert spec["tip_map"]["sha256"]
    packed = zlib.decompress(base64.b64decode(spec["tip_map"]["data_base64"]))
    assert hashlib.sha256(packed).hexdigest() == spec["tip_map"]["sha256"]
    recovered = np.frombuffer(packed, dtype="<f4").reshape(spec["tip_map"]["shape"]).copy()
    assert np.array_equal(recovered, tip.astype(np.float32))
    assert spec["tip_map"]["top_mm"] == 12.
    assert spec["tip_map"]["bottom_mm"] == 0.
    recipe = spec["regeneration"]
    replay = milling_path(recovered, {
        "frame": np.asarray(spec["tip_map"]["frame"]),
        "origin": np.asarray(spec["tip_map"]["origin_mm"]),
        "pitch": spec["tip_map"]["pitch_mm"],
        "top": spec["tip_map"]["top_mm"], "bottom": spec["tip_map"]["bottom_mm"],
    }, {"stage": recipe["stage"], "ae_mm": recipe["ae_mm"], "ap_mm": recipe["ap_mm"]},
        start_tick=recipe["start_tick"], end_tick=recipe["end_tick"])
    assert replay["path"] == result["path"]
    assert path[0]["tick"] == 100
    assert 100 <= path[-1]["tick"] < 1000


def test_rough_lead_in_never_plunges_to_deeper_safe_tip_before_ap_level():
    tip = np.full((3, 5), -10., dtype=float)
    grid = {"frame": np.eye(3), "origin": np.zeros(2),
            "pitch": 1., "top": 12., "bottom": 0.}
    result = milling_path(tip, grid, {"stage": "rough", "ae_mm": 1., "ap_mm": 4.},
                          start_tick=1, end_tick=1000)
    path = result["path"]
    # First lead-in begins at the top roughing pass, not at the -10 mm
    # finish-safe map depth. Later displayed ap levels end at 0 mm.
    assert min(point["z"] for point in path[:4]) >= 12. - 1e-8
    assert min(point["z"] for point in path if point["kind"] == "cut") >= -1e-8
    assert all(a["tick"] <= b["tick"] for a, b in zip(path, path[1:]))


def test_finish_path_preserves_map_extrema_and_bounds_display_geometry():
    tip = np.tile(np.linspace(1., 5., 50), (12, 1))
    tip[:, 24] += 3.
    result = milling_path(tip, _grid(rows=12, cols=50),
                          {"stage": "finish", "ae_mm": 1.},
                          start_tick=1, end_tick=2000)
    assert result["nlevels"] == 1
    assert len(result["path"]) <= 400
    for point in result["path"]:
        if point["kind"] != "cut":
            continue
        col = int(round(point["x"]))
        row = int(round(point["y"]))
        if 0 <= row < tip.shape[0] and 0 <= col < tip.shape[1]:
            assert point["z"] >= tip[row, col] - 1e-8
    assert max(point["z"] for point in result["path"] if point["kind"] == "cut") >= float(tip.max())
    assert result["path_spec"]["display_timing_proxy"].startswith("checker-centre event ranks")
    assert result["path_spec"]["finish_pass_order"] == ["detected_map_transitions", "floor_raster"]
    assert all(result["path"][i]["tick"] <= result["path"][i + 1]["tick"]
               for i in range(len(result["path"]) - 1))
    _assert_segments_safe(result["path"], tip, result["path_spec"]["safe_link_height_mm"])


def test_flat_degenerate_grid_is_valid_and_finish_events_use_two_rank_spans():
    tip = np.zeros((3, 5), dtype=float)
    result = milling_path(tip, {"frame": np.eye(3), "origin": np.zeros(2),
                                "pitch": 1., "top": 0., "bottom": 0.},
                          {"stage": "finish", "ae_mm": 1.},
                          start_tick=10, end_tick=1010)
    assert result["order_span"] == 2 * tip.size
    assert result["path_spec"]["time_basis"].startswith("checker-centre rank clock")
    assert all(result["path"][i]["tick"] <= result["path"][i + 1]["tick"]
               for i in range(len(result["path"]) - 1))


def test_finish_sparse_contour_last_row_retract_keeps_ticks_monotonic():
    tip = np.full((5, 9), 2., dtype=float)
    tip[:3, :] += np.linspace(0., 2., 9)[None, :]
    result = milling_path(tip, _grid(rows=5, cols=9),
                          {"stage": "finish", "ae_mm": 1.},
                          start_tick=0, end_tick=1000)
    path = result["path"]
    assert result["path_spec"]["displayed_rows"][-1] == 4
    assert all(path[i]["tick"] <= path[i + 1]["tick"] for i in range(len(path) - 1))


def test_long_rough_display_retains_first_and_last_levels_and_rows():
    tip = np.full((18, 12), 1.5, dtype=float)
    result = milling_path(tip, {"frame": np.eye(3), "origin": np.zeros(2),
                                "pitch": 1., "top": 60., "bottom": 0.},
                          {"stage": "rough", "ae_mm": 1., "ap_mm": 1.},
                          start_tick=0, end_tick=5000)
    spec = result["path_spec"]
    assert len(spec["displayed_levels"]) > 1
    assert spec["displayed_levels"][0] == 0
    assert spec["displayed_levels"][-1] == result["nlevels"] - 1
    assert spec["displayed_rows"][0] == 0
    assert spec["displayed_rows"][-1] == tip.shape[0] - 1
    assert len(result["path"]) <= 400
    assert all(result["path"][i]["tick"] <= result["path"][i + 1]["tick"]
               for i in range(len(result["path"]) - 1))
