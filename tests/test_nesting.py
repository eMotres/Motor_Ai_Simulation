"""Laser nesting (production/nesting.py): the geometry read from a DXF and the placement, on synthetic shapes (rectangles, L-shapes, rings with
holes).  Every claim is checked independently of the module's own check with shapely."""
from __future__ import annotations

import json
import time

import pytest

ezdxf = pytest.importorskip("ezdxf")
shapely = pytest.importorskip("shapely")

from shapely.geometry import Polygon  # noqa: E402

from motor_ai_sim.production import nesting as N  # noqa: E402


def dxf(path, build, units=4):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = units
    build(doc.modelspace())
    doc.saveas(str(path))
    return path


def rect(w, h):
    return lambda m: m.add_lwpolyline([(0, 0), (w, 0), (w, h), (0, h)], close=True)


def lshape(m):
    for a, b in (((0, 0), (60, 0)), ((60, 0), (60, 20)), ((60, 20), (20, 20)), ((20, 20), (20, 50)), ((20, 50), (0, 50)), ((0, 50), (0, 0))):
        m.add_line(a, b)                                                   # loose LINEs: joined at their ends


def ring(m):
    m.add_circle((30, 30), 30)
    m.add_circle((30, 30), 12)


def rounded(m):                                                              # a slot: two lines and two arcs
    m.add_line((10, 0), (50, 0))
    m.add_arc((50, 10), 10, -90, 90)
    m.add_line((50, 20), (10, 20))
    m.add_arc((10, 10), 10, 90, 270)


@pytest.fixture()
def shapes(tmp_path):
    return {"rect": dxf(tmp_path / "rect.dxf", rect(50, 30)), "L": dxf(tmp_path / "l.dxf", lshape), "ring": dxf(tmp_path / "ring.dxf", ring),
            "slot": dxf(tmp_path / "slot.dxf", rounded)}


def pieces(shapes, qty):
    return [N.Piece(k, N.read_shape(v, k), qty[k], k) for k, v in shapes.items() if k in qty]


def test_the_shapes_are_read_with_their_holes(shapes):
    r, l, o, s = (N.read_shape(shapes[k], k) for k in ("rect", "L", "ring", "slot"))
    assert abs(r.area - 1500) < 1e-6 and len(r.interiors) == 0
    assert abs(l.area - (60 * 20 + 20 * 30)) < 1e-6
    assert len(o.interiors) == 1 and abs(o.area - (3.14159265 * (30 ** 2 - 12 ** 2))) < 0.5            # flattened circles: within the chord tolerance
    assert abs(s.area - (40 * 20 + 3.14159265 * 100)) < 0.5


def test_open_and_bad_contours_are_refused_with_the_part_named(tmp_path):
    openc = dxf(tmp_path / "open.dxf", lambda m: [m.add_line((0, 0), (10, 0)), m.add_line((10, 0), (10, 10)), m.add_line((10, 10), (0, 0.5))])
    with pytest.raises(N.NestError) as e:
        N.read_shape(openc, "Copper bar 3")
    assert e.value.code == "open_contour" and "Copper bar 3" in str(e.value) and str(tmp_path) not in str(e.value)
    two = dxf(tmp_path / "two.dxf", lambda m: [rect(10, 10)(m), m.add_lwpolyline([(30, 0), (40, 0), (40, 10), (30, 10)], close=True)])
    with pytest.raises(N.NestError) as e:
        N.read_shape(two, "Pair")
    assert e.value.code == "two_outer_contours"
    island = dxf(tmp_path / "island.dxf", lambda m: [m.add_circle((0, 0), 30), m.add_circle((0, 0), 20), m.add_circle((0, 0), 5)])
    with pytest.raises(N.NestError) as e:
        N.read_shape(island, "Disc")
    assert e.value.code == "island"
    empty = dxf(tmp_path / "empty.dxf", lambda m: m.add_text("hello"))
    with pytest.raises(N.NestError) as e:
        N.read_shape(empty, "Label")
    assert e.value.code == "dxf_empty"
    bad = tmp_path / "bad.dxf"
    bad.write_text("not a dxf")
    with pytest.raises(N.NestError) as e:
        N.read_shape(bad, "Junk")
    assert e.value.code == "dxf_unreadable"


def test_inches_are_converted(tmp_path):
    p = dxf(tmp_path / "in.dxf", rect(2, 1), units=1)
    assert abs(N.read_shape(p).area - 2 * 25.4 * 25.4) < 1e-6


def independent_check(res, gap):
    polys = [p.polygon for p in res.placed]
    for p in polys:
        x0, y0, x1, y1 = p.bounds
        assert x0 >= gap - 1e-6 and y0 >= gap - 1e-6 and x1 <= res.width - gap + 1e-6 and y1 <= res.length - gap + 1e-6
    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            assert polys[i].distance(polys[j]) >= gap - 1e-6, (i, j)


def test_every_piece_is_placed_without_overlap_and_with_the_gap(shapes):
    qty = {"rect": 6, "L": 4, "ring": 3, "slot": 5}
    t0 = time.time()
    res = N.nest(pieces(shapes, qty), width=500, gap=1.0, mirror=True, rot_step=30)
    assert len(res.placed) == sum(qty.values())
    counts = {}
    for p in res.placed:
        counts[p.piece] = counts.get(p.piece, 0) + 1
    assert counts == qty
    independent_check(res, 1.0)
    expected_area = sum(N.read_shape(shapes[k]).area * n for k, n in qty.items())
    assert abs(res.area - expected_area) < 1e-6                                   # the contours are the originals moved, not re-drawn
    assert res.utilisation > 0.45
    print("nest: %d pieces, %.0f x %.1f mm, utilisation %.1f %%, %.1f s" % (len(res.placed), res.width, res.length, 100 * res.utilisation, time.time() - t0))


def test_a_larger_gap_is_respected_and_mirroring_can_be_switched_off(shapes):
    res = N.nest(pieces(shapes, {"L": 6, "rect": 4}), width=400, gap=5.0, mirror=False, rot_step=90)
    independent_check(res, 5.0)
    assert not any(p.mirrored for p in res.placed)
    mir = N.nest(pieces(shapes, {"L": 6, "rect": 4}), width=400, gap=5.0, mirror=True, rot_step=90)
    independent_check(mir, 5.0)
    assert mir.length <= res.length + 1e-6                                          # more freedom never makes it longer here


def test_the_same_input_gives_the_same_nesting(shapes, tmp_path):
    a = N.nest(pieces(shapes, {"rect": 5, "L": 3, "ring": 2}), width=300, gap=1.0, rot_step=45)
    b = N.nest(pieces(shapes, {"rect": 5, "L": 3, "ring": 2}), width=300, gap=1.0, rot_step=45)
    assert [(p.piece, p.index, round(p.dx, 6), round(p.dy, 6), p.angle, p.mirrored) for p in a.placed] == [(p.piece, p.index, round(p.dx, 6), round(p.dy, 6), p.angle, p.mirrored) for p in b.placed]
    assert a.length == b.length
    d1, d2 = tmp_path / "a.dxf", tmp_path / "b.dxf"
    N.write_dxf(a, d1)
    N.write_dxf(b, d2)
    assert N.sha256_of(d1) == N.sha256_of(d2)


def test_the_dxf_has_the_layers_the_contours_and_the_sheet(shapes, tmp_path):
    res = N.nest(pieces(shapes, {"ring": 2, "rect": 2}), width=300, gap=1.0, rot_step=90)
    out = tmp_path / "n.dxf"
    N.write_dxf(res, out)
    doc = ezdxf.readfile(str(out))
    assert int(doc.header["$INSUNITS"]) == 4
    cut = [e for e in doc.modelspace() if e.dxf.layer == "CUT"]
    sheet = [e for e in doc.modelspace() if e.dxf.layer == "SHEET"]
    assert len(cut) == 2 * 2 + 2 and len(sheet) == 1                              # 2 rings (outer + hole each) + 2 rectangles
    xs = [p[0] for p in sheet[0].get_points()]
    ys = [p[1] for p in sheet[0].get_points()]
    assert (max(xs), max(ys)) == (res.width, res.length)
    png = tmp_path / "n.png"
    N.write_png(res, png, "test")
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_piece_wider_than_the_sheet_and_too_many_pieces_are_refused(shapes):
    with pytest.raises(N.NestError) as e:
        N.nest(pieces(shapes, {"L": 1}), width=40, gap=1.0)
    assert e.value.code == "too_wide"
    with pytest.raises(N.NestError) as e:
        N.nest([N.Piece("r", N.read_shape(shapes["rect"]), N.MAX_PIECES + 1)], width=500)
    assert e.value.code == "too_many"
    with pytest.raises(N.NestError):
        N.nest(pieces(shapes, {"rect": 3}), width=500, deadline=time.time() - 1)


def test_the_release_check_refuses_overlap_gap_and_edge_violations(shapes):
    from shapely import affinity
    res = N.nest(pieces(shapes, {"rect": 2}), width=300, gap=1.0, rot_step=90)
    N.check(res, 2)
    a, b = res.placed
    b.polygon = affinity.translate(a.polygon, 10, 0)                                  # overlaps the first
    with pytest.raises(N.NestError) as e:
        N.check(res, 2)
    assert e.value.code == "check_failed"
    b.polygon = affinity.translate(a.polygon, 50.5, 0)                                # 0.5 mm apart: less than the gap
    with pytest.raises(N.NestError):
        N.check(res, 2)
    b.polygon = affinity.translate(a.polygon, 0, 0.0)
    res.placed = res.placed[:1]
    with pytest.raises(N.NestError):
        N.check(res, 2)                                                               # a piece is missing


def test_the_worker_entry_point_runs_a_job(shapes, tmp_path):
    job = {"settings": {"default_width_mm": 300, "gap_mm": 1.0, "mirror": True, "rot_step": 90}, "time_limit_s": 60,
           "groups": [{"key": "copper|2", "material": "Copper", "thickness_mm": 2.0, "parts": [{"part_id": "r", "name": "Bar", "dxf": str(shapes["rect"]), "qty": 3}]}]}
    jp = tmp_path / "job.json"
    jp.write_text(json.dumps(job))
    out = tmp_path / "out"
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert N.main([str(jp), str(out)]) == 0
    res = json.loads(buf.getvalue())["groups"][0]
    assert res["parts"] == 3 and res["files"]["dxf"]["name"] == "nesting_Copper_2mm.dxf" and (out / "nesting_Copper_2mm.dxf").is_file() and res["chord_tol_mm"] == 0.01
    job["groups"][0]["parts"][0]["dxf"] = str(tmp_path / "missing.dxf")
    jp.write_text(json.dumps(job))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert N.main([str(jp), str(out)]) == 3                                       # every group failed
    doc = json.loads(buf.getvalue())
    assert doc["error"]["code"] == "dxf_unreadable" and doc["failed"][0]["key"] == "copper|2" and doc["groups"] == []


def test_chain_ends_that_agree_within_the_snap_close_even_across_a_rounding_boundary(tmp_path):
    """Real exporter files (2026-11-30): a LINE-and-ARC contour whose neighbouring ends differ by ~6e-5 mm was reported as an open contour, because the
    coordinates were rounded to a 0.001 mm grid and two ends straddling a rounding boundary landed on different points.  Pinned with a synthetic contour:
    every joint is nudged by 0.0004 mm to the other side of x = 0.0005 / y = 0.0005 (and an arc crosses 0 / 360 degrees)."""
    eps = 0.0004
    import math

    def build(m):
        m.add_line((0.0005 - eps / 2, 0.0), (40.0, 0.0))
        m.add_arc((40.0, 10.0), 10.0, -90.0, 90.0)                             # ends at (40, 0) and (40, 20): crosses 0 degrees
        m.add_line((40.0 + 0.0003, 20.0 + 0.0002), (0.0005 + eps / 2, 20.0))
        m.add_arc((0.0, 10.0), 10.0, 90.0, 270.0)                              # ends at (0, 20) and (0, 0)
    s = N.read_shape(dxf(tmp_path / "joint.dxf", build))
    assert abs(s.area - (40.0 * 20.0 + math.pi * 100.0)) < 1.0
    far = dxf(tmp_path / "gap.dxf", lambda m: (m.add_line((0, 0), (40, 0)), m.add_line((40.0 + 0.01, 0), (40, 20)), m.add_line((40, 20), (0, 20)),
                                               m.add_line((0, 20), (0, 0))))
    with pytest.raises(N.NestError) as e:                                      # a real gap (0.01 mm > snap) is still an open contour
        N.read_shape(far)
    assert e.value.code == "open_contour"


def test_a_failed_group_names_its_material_and_thickness_and_does_not_stop_the_others(tmp_path, capsys):
    good = dxf(tmp_path / "good.dxf", rect(30, 20))
    bad = dxf(tmp_path / "bad.dxf", lambda m: (m.add_line((0, 0), (40, 0)), m.add_line((40.5, 0), (40, 20)), m.add_line((40, 20), (0, 20)), m.add_line((0, 20), (0, 0))))
    job = {"settings": {"default_width_mm": 300, "sheet_width_mm": {}, "gap_mm": 1.0, "mirror": False},
           "groups": [{"key": "copper|0.4", "material": "copper", "thickness_mm": 0.4, "parts": [{"part_id": "p1", "name": "A", "dxf": str(bad), "qty": 2}]},
                      {"key": "fr4|0.2", "material": "FR4", "thickness_mm": 0.2, "parts": [{"part_id": "p2", "name": "B", "dxf": str(good), "qty": 3}]}]}
    (tmp_path / "job.json").write_text(json.dumps(job), encoding="utf-8")
    assert N.main([str(tmp_path / "job.json"), str(tmp_path / "out")]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert [g["key"] for g in doc["groups"]] == ["fr4|0.2"]
    f = doc["failed"][0]
    assert (f["key"], f["code"], f["material"], f["thickness_mm"]) == ("copper|0.4", "open_contour", "copper", 0.4)
