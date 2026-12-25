"""STEP files of the gears (gears/step_export.py) and POST /api/gears/step.

Pins: one valid solid per different gear, diameters and flanks of the outline, meshing by the placement table, the zip and the refusals.
"""
from __future__ import annotations

import csv
import io
import math
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.gears import GearSpec, GearboxRequest, PairStageSpec, PlanetaryStageSpec, step_export as sx
from motor_ai_sim.gears.outline import generate_gear_outline
from motor_ai_sim.routes.gears import router

cq = pytest.importorskip("cadquery")


def gear(z, **kw):
    return GearSpec(z, 1., 6., tooth_thickness_allowance_mm=.02, **kw)


def planetary():
    return PlanetaryStageSpec("pl", gear(18), gear(18), gear(54, is_internal=True), stage_id="stage_pl")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", set())
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_outline_curves_stay_on_the_involute():
    """A flank spline through the points of one density passes through the exact involute between them."""
    for g in sx.gear_files([planetary()]):
        flanks = [run for kind, run in sx.outline_curves(g.outline) if kind == "spline" and all(sx._on_involute(g.outline, p) for p in run)]
        assert len(flanks) == 2 * g.outline.z
        edge = cq.Edge.makeSpline([cq.Vector(x, y, 0) for x, y in flanks[0]])
        pitch = 2 * math.pi / g.outline.z
        for i in range(101):
            p = edge.positionAt(i / 100)
            r, a = math.hypot(p.x, p.y), math.atan2(p.y, p.x)
            off = abs(a - round(a / pitch) * pitch)
            assert abs(off - sx._involute_half_angle(g.outline, r)) * r < 1e-4                    # mm


OUTLINE_GEARS = {"plain": (40, .6, dict(x=.35)), "undercut": (12, 1., {}), "helical": (25, 1., dict(beta_deg=20.))}
FILLET_END = 15                                                                                    # 3 root-arc points, then 13 fillet points


def outline_of(name, allowance):
    z, m, kw = OUTLINE_GEARS[name]
    return generate_gear_outline(GearSpec(z, m, 6., tooth_thickness_allowance_mm=allowance, **kw), points_per_flank=16, points_per_fillet=12)


@pytest.mark.parametrize("name", sorted(OUTLINE_GEARS))
@pytest.mark.parametrize("allowance", [0., .01, .05])
def test_root_fillet_meets_the_involute(name, allowance):
    """The trochoid ends on the involute also for a thinned tooth: no step where the flank starts."""
    o = outline_of(name, allowance)
    x, y = o.outline_mm[FILLET_END]
    assert abs(abs(math.atan2(y, x)) - sx._involute_half_angle(o, math.hypot(x, y))) < 1e-9


# points 3, 9, 15 and 20 of the outline before the trochoid took the allowance with its right sign (release a58cc97a)
OUTLINE_BEFORE = {
    "plain": (2721, [(11.42750677124914, -0.8623740447480022), (11.48358312617721, -0.7263989362302995),
                     (11.641898765829122, -0.6377899272765161), (11.931473153687572, -0.5645816264974367)]),
    "undercut": (817, [(4.601070039724824, -1.1801078296268537), (4.803883643834986, -0.8906775598279502),
                       (5.591474334873563, -0.8204773863130651), (5.7726187744045605, -0.8134349883529856)]),
    "helical": (1701, [(11.967274660418791, -1.4284243411689044), (12.08895878856925, -1.1738963006481449),
                       (12.527568570384242, -0.9944773226045202), (12.876572197270438, -0.9414172376596615)]),
}


@pytest.mark.parametrize("name", sorted(OUTLINE_BEFORE))
def test_outline_without_allowance_is_unchanged(name):
    o = outline_of(name, 0.)
    count, points = OUTLINE_BEFORE[name]
    assert len(o.outline_mm) == count
    for i, p in zip((3, 9, 15, 20), points):
        assert tuple(o.outline_mm[i]) == pytest.approx(p, abs=1e-12)


def test_a_gear_keeps_its_own_bore():
    """``bore_diameter_mm`` of a sun or planet becomes one plain hole through the whole width; a bore that cuts the teeth is refused."""
    unit = lambda d: PlanetaryStageSpec("pl", gear(18), gear(18, bore_diameter_mm=d), gear(54, is_internal=True), stage_id="stage_pl")
    sun, ring, planet = sx.gear_files([unit(8.)])
    plain = sx.gear_files([unit(None)])[-1]
    assert (sun.bore_mm, planet.bore_mm, ring.bore_mm) == (None, 8., None)
    s = sx.gear_solid(planet)
    holes = [f for f in s.Faces() if f.geomType() == "CYLINDER" and abs(f.Area() - math.pi * 8. * 6.) < 1e-6]
    assert s.isValid() and len(holes) == 1
    assert sx.gear_solid(plain).Volume() - s.Volume() == pytest.approx(math.pi * 16. * 6., rel=1e-9)
    planet.bore_mm = planet.outline.d_f_mm
    with pytest.raises(ValueError, match="smaller than the root diameter"):
        sx.gear_solid(planet)


@pytest.mark.parametrize("own, through, expected", [(8., 5., 8.), (5., 8., 8.), (None, 5., 5.), (8., None, 8.)])
def test_a_sun_gets_the_larger_of_its_own_and_the_through_bore(own, through, expected):
    st = PlanetaryStageSpec("pl", gear(18, bore_diameter_mm=own), gear(18), gear(54, is_internal=True), stage_id="stage_pl")
    files = sx.gear_files([st], through_bore_mm=through)
    assert [(g.role, g.bore_mm) for g in files] == [("sun", expected), ("ring", None), ("planet", None)]


def test_a_through_bore_that_does_not_pass_the_sun_is_refused(client):
    """The 3-D view only flags it; a file of a solid sun would hide it."""
    with pytest.raises(ValueError, match="S1_sun: through bore 17.0 mm must be smaller than the root diameter"):
        sx.gear_files([planetary()], through_bore_mm=17.)
    r = client.post("/api/gears/step", json=GearboxRequest([planetary()], through_bore_mm=17.).to_dict())
    assert r.status_code == 422 and "through bore" in r.json()["detail"]["errors"][0]["message"]


def test_planetary_files_are_valid_and_mesh_by_the_placement_table(tmp_path):
    files = sx.gear_files([planetary()], ring_outer_diameters_mm=[62.])
    assert [(g.part, len(g.placements)) for g in files] == [("S1_sun", 1), ("S1_ring", 1), ("S1_planet", 3)]
    paths = sx.write_step_files(files, tmp_path, unit="Unit 1", revision="B")
    assert [p.name for p in paths] == ["S1_sun_Unit_1_3d_revB.step", "S1_ring_Unit_1_3d_revB.step", "S1_planet_Unit_1_3d_revB.step",
                                       "gears.csv", "placement.csv", "README.txt"]
    rows = {r["file"]: r for r in csv.DictReader((tmp_path / "gears.csv").open())}
    solids = {}
    for g, p in zip(files, paths):
        s = cq.importers.importStep(str(p))
        assert s.solids().size() == 1 and s.val().isValid()
        solids[p.name] = s.solids().val()
        size = 62. if g.outline.is_internal else g.outline.d_a_mm
        assert s.val().BoundingBox().zlen == pytest.approx(6.) and s.val().BoundingBox().xlen == pytest.approx(size, abs=.05 * size)
        assert s.val().Volume() == pytest.approx(float(rows[p.name]["volume_mm3"]), rel=1e-6)
    put = [solids[r["file"]].rotate(cq.Vector(), cq.Vector(0, 0, 1), float(r["own_rotation_deg"])).translate(cq.Vector(*(float(r[k]) for k in ("x_mm", "y_mm", "z_mm"))))
           for r in csv.DictReader((tmp_path / "placement.csv").open())]
    for i, a in enumerate(put):
        for b in put[i + 1:]:
            assert a.intersect(b).Volume() < 1e-6
    turned = put[2].rotate(put[2].Center(), put[2].Center() + cq.Vector(0, 0, 1), 10.)                   # half a tooth off: the check sees an overlap
    assert turned.intersect(put[0]).Volume() > 1.


def test_helical_gear_is_a_solid():
    st = PairStageSpec("h", gear(20, beta_deg=15., hand="right"), gear(30, beta_deg=15., hand="left"), stage_id="stage_h")
    for g in sx.gear_files([st], through_bore_mm=5.):
        s = sx.gear_solid(g)
        assert s.isValid() and s.Volume() > 0 and s.BoundingBox().zlen == pytest.approx(6., abs=1e-3)


def test_ring_blank_below_the_root_is_refused():
    ring = sx.gear_files([planetary()], ring_outer_diameters_mm=[50.])[1]
    with pytest.raises(ValueError, match="outer diameter"):
        sx.gear_solid(ring)


def test_route_answers_a_zip_and_refuses_a_bad_body(client):
    body = GearboxRequest([planetary()]).to_dict()                                                       # the record of a point: the route takes any operation
    r = client.post("/api/gears/step?unit=Joint/80&revision=C", json=body)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"] == 'attachment; filename="Gears_Joint_80_3d_revC.zip"'
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert names == ["S1_sun_Joint_80_3d_revC.step", "S1_ring_Joint_80_3d_revC.step", "S1_planet_Joint_80_3d_revC.step", "gears.csv", "placement.csv", "README.txt"]
    assert client.post("/api/gears/step", json=[1]).status_code == 422
    body["stages"][0]["sun"]["z"] = -3
    r = client.post("/api/gears/step", json=body)
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["path"] == "/stages/0/sun/z"


def test_route_is_staff_only(client, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.com"})
    monkeypatch.setattr(auth, "resolve_user", lambda authorization, **kw: {"uid": "u", "email": "u@example.com", "role": "user"} if authorization else None)
    assert client.post("/api/gears/step", json={}).status_code == 401
    assert client.post("/api/gears/step", json={}, headers={"Authorization": "Bearer user"}).status_code == 403
