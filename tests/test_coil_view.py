# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""The coils of the 3-D view (Geometry > Active, Materials): ``GET /api/geometry/mesh_extruded?coils=wound``.

* the drawn strip lies in the copper of the section the solver uses, is a closed body of the copper's volume, one body for all coils;
* what the builder does not wind, or refuses, is drawn as the envelope with a reason - never an error, never a missing coil;
* the answer without the parameter, and who may read the route at all, stay as they were."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("SB_NO_MESH_WARMUP", "1")

from fastapi.testclient import TestClient  # noqa: E402

from motor_ai_sim import coil_view as CV  # noqa: E402
from motor_ai_sim.api import app  # noqa: E402
from motor_ai_sim.routes import geometry as G  # noqa: E402
from motor_ai_sim.simulation.static3d import strip_coil as SC  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
#: machines whose geometry is open
OPEN = {"30": ("CIANO14 30_10", "L10"), "100": ("100 mm · 24s-28p mid-torque", "L15"), "150": ("CIANO20 150_35 new", "L35")}
client = TestClient(app)


def _card(key: str) -> dict:
    import yaml
    from motor_ai_sim.passport_v1.snapshot import resolve_geometry
    die, cfg = OPEN[key]
    d = ROOT / "config" / "dies" / die
    return dict(resolve_geometry(*(yaml.safe_load((d / f).read_text(encoding="utf-8")) for f in ("die.yaml", cfg + ".yaml"))))


@pytest.fixture(autouse=True)
def own_caches():
    for c in (G._mesh2d_cache, G._mesh_extruded_cache):
        c["hash"], c["data"] = None, None
    yield


def _ask(geo: dict, **more) -> dict:
    r = client.get("/api/geometry/mesh_extruded", params={"geo": json.dumps(geo), "coils": "wound", **more})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _body(m: dict):
    return np.asarray(m["vertices"], float), np.asarray(m["faces"], int)


def _volume(v: np.ndarray, f: np.ndarray) -> float:
    return float(np.einsum("ij,ij->", v[f[:, 0]], np.cross(v[f[:, 1]], v[f[:, 2]])) / 6.0)


def _closed(v: np.ndarray, f: np.ndarray) -> bool:
    """Every edge is walked once in each direction (points in one place are one point)."""
    _, at = np.unique(np.round(v, 4), axis=0, return_inverse=True)
    f = at.reshape(-1)[f]
    e = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    n = int(e.max()) + 1
    there, back = np.sort(e[:, 0] * n + e[:, 1]), np.sort(e[:, 1] * n + e[:, 0])
    return bool(np.array_equal(there, back))


def _coils(d: dict) -> list:
    return sorted((k for k in d if k.startswith("coil_")), key=lambda k: int(k[5:]))


# ── the real coil ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key", sorted(OPEN))
def test_the_drawn_coil_is_the_copper_of_the_section(key):
    """Straight legs exactly on the section's polygons, end turns and leads beyond the stack, a closed body with the copper's volume."""
    from shapely.geometry import Point
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    geo = _card(key)
    d = _ask(geo)
    assert (d["_coils"]["kind"], d["_coils"]["reason"]) == ("wound", None)
    v, f = _body(d["coil_0"])
    assert _closed(v, f)
    stack = float(geo["motor_length"])
    how = CV.resolve(geo)
    coil = SC.strip_coil_from_geo(geo, how, stack_mm=stack)
    assert _volume(v, f) == pytest.approx(coil.copper_volume(), rel=0.005)
    # the leads are the lowest point, the end turn the highest
    assert v[:, 2].min() == pytest.approx(-stack / 2.0 - coil.z_leg - how["coil_lead_total"], abs=1e-3)
    assert v[:, 2].max() == pytest.approx(coil.end_height, abs=1e-3)       # above the stack, whose upper side is z = 0
    # the legs run from end to end of the stack: the corners at the ends of the straight part are corners of the solver's polygons
    motor = CadQueryMotor()
    motor.set_parameters(geo)
    polys = motor.get_2d_polygons()
    own = polys["coils"][:len(polys["coils"]) // len(_coils(d))]
    legs = v[np.abs(np.abs(v[:, 2] + stack / 2.0) - coil.z_leg) < 1e-3]
    assert len(legs) >= 8 * len(own) / 2
    assert max(min(p.boundary.distance(Point(x, y)) for p in own) for x, y, _ in legs) < 1e-3


@pytest.mark.parametrize("key", sorted(OPEN))
def test_every_coil_is_the_first_one_turned_to_its_tooth(key):
    geo = _card(key)
    d, flat = _ask(geo), client.get("/api/geometry/mesh_extruded", params={"geo": json.dumps(geo)}).json()
    assert _coils(d) == _coils(flat)                              # no coil is lost
    for k in _coils(d)[1:]:
        assert set(d[k]) == {"same_as", "rotation_deg"} and d[k]["same_as"] == "coil_0"
        a = math.radians(d[k]["rotation_deg"])
        old = np.asarray(flat[k]["vertices"], float)[:, :2]
        first = np.asarray(flat["coil_0"]["vertices"], float)[:, :2] @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
        assert np.abs(old - first).max() < 1e-3


def test_the_strips_edges_are_lines_and_not_triangles():
    """Four long edges of the strip and its two cut ends: runs of vertices, each inside the vertex list."""
    m = _ask(_card("30"))["coil_0"]
    assert len(m["edges"]) == 6
    assert sum(n for _, n in m["edges"]) < m["vertex_count"] + 1 and all(0 <= a and a + n <= m["vertex_count"] and n >= 2 for a, n in m["edges"])


@pytest.mark.parametrize("change", [{"motor_length": 7.0}, {"motor_length": 40.0}, {"num_wires_per_slot": 3}, {"air_gap": 0.4}])
def test_a_changed_parameter_is_drawn(change):
    geo = {**_card("30"), **change}
    d = _ask(geo)
    assert d["_coils"]["kind"] == "wound"
    v, f = _body(d["coil_0"])
    coil = SC.strip_coil_from_geo(geo, CV.resolve(geo), stack_mm=float(geo["motor_length"]))
    assert _closed(v, f) and _volume(v, f) == pytest.approx(coil.copper_volume(), rel=0.005)


def test_strips_side_by_side_have_two_leads_and_say_that_the_links_are_not_drawn():
    geo = {**_card("30"), "wire_split": 2, "wire_width": 1.0}
    d = _ask(geo)
    assert d["_coils"]["kind"] == "wound" and d["_coils"]["links_not_drawn"] is True
    v, f = _body(d["coil_0"])
    assert _closed(v, f)
    ends = v[np.abs(v[:, 2] - v[:, 2].min()) < 1e-3]
    assert (ends[:, 0] < 0).any() and (ends[:, 0] > 0).any() and np.ptp(np.abs(ends[:, 0])) < 2.0 * 2.0 + 0.5


# ── the envelope ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _envelope(d: dict, reason: str, stack: float, geo: dict) -> None:
    assert (d["_coils"]["kind"], d["_coils"]["reason"]) == ("envelope", reason)
    v, f = _body(d["coil_0"])
    assert _closed(v, f) and _volume(v, f) > 0.0 and "edges" not in d["coil_0"]
    how = CV.resolve(geo)
    assert v[:, 2].max() > how["coil_straight_extra"] / 2.0       # above the stack ...
    assert v[:, 2].min() == pytest.approx(-stack - v[:, 2].max(), abs=1e-3)      # ... and as far below it: no leads
    assert all(d[k]["same_as"] == "coil_0" for k in _coils(d)[1:])


def test_round_wire_gets_a_smooth_end_turn():
    geo = {**_card("30"), "wire_width": 0.6, "wire_height": 0.6}
    _envelope(_ask(geo), "round_wire", float(geo["motor_length"]), geo)


@pytest.mark.parametrize("pair,reason", [("turn 1 / turn 2", "touches_itself"), ("coil / neighbour coil", "touches_neighbour"),
                                         ("copper / stator iron", "touches_stator"), ("coil with end turns / rotor", "touches_rotor")])
def test_a_refused_coil_is_an_envelope_with_the_reason(monkeypatch, pair, reason):
    def refuse(*a, **k):
        raise SC.CoilIntersection(pair, "end turn", -0.1)
    monkeypatch.setattr(SC, "require_no_intersections", refuse)
    geo = _card("30")
    _envelope(_ask(geo), reason, float(geo["motor_length"]), geo)


def test_strands_in_hand_are_an_envelope(monkeypatch):
    def refuse(*a, **k):
        raise NotImplementedError("strands in hand")
    monkeypatch.setattr(SC, "strip_coil_from_geo", refuse)
    geo = _card("30")
    _envelope(_ask(geo), "strands_in_hand", float(geo["motor_length"]), geo)


def test_when_nothing_can_be_drawn_the_section_stays(monkeypatch):
    """The coils are then the extruded section, all of them, exactly as without the parameter."""
    monkeypatch.setattr(CV, "_block", lambda *a: (_ for _ in ()).throw(ValueError("no")))
    geo = {**_card("30"), "wire_width": 0.6, "wire_height": 0.6}
    d, flat = _ask(geo), client.get("/api/geometry/mesh_extruded", params={"geo": json.dumps(geo)}).json()
    assert d["_coils"]["kind"] == "straight"
    assert {k: d[k] for k in _coils(d)} == {k: flat[k] for k in _coils(flat)}


# ── the answer as before, the cache ───────────────────────────────────────────────────────────────────────────────────

def test_without_the_parameter_the_answer_has_nothing_new():
    d = client.get("/api/geometry/mesh_extruded", params={"geo": json.dumps(_card("30"))}).json()
    assert "_coils" not in d and all(set(d[k]) == {"vertices", "faces", "vertex_count", "face_count"} for k in _coils(d))
    assert client.get("/api/geometry/mesh_extruded", params={"geo": json.dumps(_card("30")), "coils": "round"}).status_code == 422


def test_one_machine_is_built_once_and_a_changed_lead_is_a_new_picture(monkeypatch):
    from motor_ai_sim import coil_build as CB
    built = []
    real = CV.draw
    monkeypatch.setattr(CV, "draw", lambda *a: built.append(1) or real(*a))
    geo = _card("30")
    a, b = _ask(geo), _ask(geo)
    assert len(built) == 1 and a["_coils"]["key"] == b["_coils"]["key"]
    rule = CB.coil_parameters
    monkeypatch.setattr(CB, "coil_parameters", lambda *x, **k: {**rule(*x, **k), "coil_lead_total": 11.0})
    c = _ask(geo)
    assert len(built) == 2 and c["_coils"]["key"] != a["_coils"]["key"]
    assert min(p[2] for p in c["coil_0"]["vertices"]) < min(p[2] for p in a["coil_0"]["vertices"]) - 1.0


# ── who may read it ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_refused_reader_gets_no_coil(monkeypatch):
    from motor_ai_sim import auth
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setenv("AUTH_SECRET", "test-secret-not-the-real-one")
    monkeypatch.setenv("PUBLIC_EXHIBIT", "0")
    for more in ({}, {"coils": "wound"}):
        r = client.get("/api/geometry/mesh_extruded", params={"geo": json.dumps(_card("30")), **more})
        assert r.status_code == 401
        assert "coil" not in r.text and "vertices" not in r.text


def test_the_parts_the_customer_supplies_are_not_drawn(monkeypatch):
    """A machine whose winding is excluded has no coil in either answer."""
    monkeypatch.setattr(G, "_drop_excluded_meshes", lambda data: {k: v for k, v in data.items() if not k.startswith("coil_")})
    d = _ask(_card("30"))
    assert not _coils(d) and "_coils" not in d


def test_lead_edits_are_read_only_for_who_may_open_the_full_construction(monkeypatch):
    from motor_ai_sim import coil_build as CB, construction_privacy as CP
    monkeypatch.setattr(CB, "context_with_source", lambda: ({"die": "ANY", "config": "L10"}, "scope"))
    monkeypatch.setattr(CB, "_config_blocks", lambda die, cfg: {"cad_overrides": {"coil_lead_ext": 21.0, "coil_lead_len": 13.0}, "coil_overrides": {}})
    geo = _card("30")
    monkeypatch.setattr(CP, "may_see_full_construction", lambda *a, **k: True)
    assert CV.resolve(geo)["coil_lead_total"] == pytest.approx(34.0)
    monkeypatch.setattr(CP, "may_see_full_construction", lambda *a, **k: False)
    assert CV.resolve(geo)["coil_lead_total"] == pytest.approx(CB.coil_rule(geo)["coil_lead_total"], abs=1e-3)


def test_a_core_the_customer_supplies_is_no_reason_to_lose_the_coils(monkeypatch):
    monkeypatch.setattr(G, "_drop_excluded_meshes", lambda data: {k: v for k, v in data.items() if k not in ("stator_core", "shaft")})
    d = _ask(_card("30"))
    assert "stator_core" not in d and d["_coils"]["kind"] == "wound"


@pytest.mark.parametrize("key", sorted(OPEN))
def test_the_outlines_read_from_the_picture_are_the_section(key):
    """Copper, core and shaft are the polygons of the solver, strip by strip in its order; the rotor is drawn at an angle of its own."""
    import shapely
    from motor_ai_sim.cadquery_geometry import CadQueryMotor
    geo, motor = _card(key), CadQueryMotor()
    motor.set_parameters(geo)
    data, polys = motor.get_extruded_mesh_data(), motor.get_2d_polygons()
    got = CV._section(data, _coils(data), SC.coil_angles_deg(geo))
    assert len(got["coils"]) == len(polys["coils"]) and len(got["magnets"]) == len(polys["magnets"])
    assert max(shapely.hausdorff_distance(a, b) for a, b in zip(got["coils"], polys["coils"])) < 1e-9
    for k in ("stator", "shaft"):
        assert got[k].symmetric_difference(polys[k]).area < 1e-6
    assert got["rotor"].area == pytest.approx(polys["rotor"].area, rel=1e-6)
