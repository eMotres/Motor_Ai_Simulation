"""From a STEP file to the answer, each step in its own process as on the server: the textbook again, bolts, a glued pair, a new revision
of the part, and files that must not get through."""
import json
import math

import numpy as np
import pytest

from motor_ai_sim.structural import arrays, child, faces, geometry, setup

from .grid import STEEL

cq = pytest.importorskip("cadquery")

ALU = {"name": "Aluminium 6061", "E": 69000.0, "nu": 0.33, "rho": 2700.0, "yield_mpa": 276.0, "alpha": 23.6e-6}


def step(folder, shape, name="part.step"):
    p = folder / name
    if isinstance(shape, cq.Assembly):
        shape.export(str(p), "STEP") if hasattr(shape, "export") else shape.save(str(p))
    else:
        cq.exporters.export(shape, str(p))
    return p


def read(folder, path, **kw):
    return child.call("geometry", folder, {"step": str(path), **kw})["geometry"]


def pick(geo, **want):
    """Faces by what they are: type, normal, place."""
    out = []
    for f in geo["faces"]:
        ok = all(f.get(k) == v for k, v in want.items() if k in ("type", "hole", "body"))
        if "normal" in want:
            ok = ok and "normal" in f and np.dot(f["normal"], want["normal"]) > 0.999
        if "at" in want:
            ax, v = want["at"]
            ok = ok and abs(f["centre"][ax] - v) < 1e-3
        if ok:
            out.append(f["id"])
    return out


def compute(folder, geo, raw):
    st = setup.clean(raw, geo)
    meshes = child.call("mesh", folder, {"geometry": geo, "setup": st})["meshes"]
    return child.call("solve", folder, {"geometry": geo, "setup": st})["result"], meshes


def test_a_cantilever_from_a_step_file(tmp_path):
    L, b, h = 200.0, 20.0, 10.0
    geo = read(tmp_path, step(tmp_path, cq.Workplane("XY").box(L, b, h, centered=False)))
    assert [b_["faces"] for b_ in geo["bodies"]] == [[0, 6]] and geo["bodies"][0]["volume"] == pytest.approx(L * b * h)
    assert {tuple(f["normal"]) for f in geo["faces"]} == {(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)}
    end, wall = pick(geo, normal=(1, 0, 0)), pick(geo, normal=(-1, 0, 0))
    r, meshes = compute(tmp_path, geo, {"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": wall}], "modes": 2, "power_w": 157.0,
                                        "loads": [{"kind": "force", "faces": end, "vector": [0, 0, -100.0]}], "mesh": {"size": 6.0}})
    E, I, A, G = 210000.0, b * h ** 3 / 12, b * h, 210000 / 2.6
    c = r["fine"]["cases"][0]
    print(meshes, r["two_meshes"])
    assert c["u"] == pytest.approx(100 * L ** 3 / 3 / E / I + 100 * L / (5 / 6 * G * A), rel=0.01)
    assert r["fine"]["modes"][0]["hz"] == pytest.approx(1.875104 ** 2 / 2 / math.pi / L ** 2 * math.sqrt(E * I / 7850e-12 / A), rel=0.01)
    # the root stress M/W, taken a little off the wall
    assert c["stress"] == pytest.approx(100 * L * h / 2 / I, rel=0.06)
    assert c["safety"] == pytest.approx(355 / c["stress"], rel=1e-5)
    assert r["balance"] < 1e-6 and r["upper_bound"] == ["Support 1"]
    assert r["mass"]["kg"] == pytest.approx(L * b * h * 7850e-9, rel=1e-6) and r["power_per_mass"] == pytest.approx(157 / 0.314, rel=1e-5)
    assert not any(x["mark"] for x in r["two_meshes"] if x["what"] in ("hz", "u"))
    f = arrays.read(tmp_path / "fields.bin")
    assert f["tri"].max() < len(f["pos"]) and len(f["face"]) == len(f["tri"]) and set(np.unique(f["face"])) == set(range(6))
    assert np.linalg.norm(f["u0"], axis=1).max() == pytest.approx(c["u"], rel=1e-3) and np.abs(f["mode0"]).max() <= 1 + 1e-6
    p = f["pos"][f["tri"]]                                              # the surface is closed and turned outwards
    assert np.einsum("ij,ij->", p[:, 0], np.cross(p[:, 1], p[:, 2])) / 6 == pytest.approx(L * b * h, rel=1e-4)


def plate(holes=40.0, thick=10.0, wide=120.0):
    return (cq.Workplane("XY").box(wide, wide, thick).faces(">Z").workplane().rect(2 * holes, 2 * holes, forConstruction=True).vertices().hole(8.5)
            .faces(">Z").workplane().hole(30))


def test_bolts_seats_and_remote_mass(tmp_path):
    geo = read(tmp_path, step(tmp_path, plate()))
    holes = [f for f in geo["faces"] if f.get("hole") and abs(f["radius"] - 4.25) < 1e-6]
    bore = [f["id"] for f in geo["faces"] if f.get("hole") and abs(f["radius"] - 15) < 1e-6]
    assert len(holes) == 4 and len(bore) == 1
    for f in holes:
        assert len(f["ends"]) == 2 and all(e["plane"] is not None for e in f["ends"])
        assert sorted(round(e["centre"][2], 6) for e in f["ends"]) == [-5.0, 5.0]
    raw = {"bodies": [{"material": ALU}], "modes": 3, "mesh": {"size": 7.0},
           "supports": [{"kind": "bolts", "faces": [f["id"] for f in holes], "hold": "seat", "seat_d": 16.0, "end": 0}],
           "masses": [{"faces": bore, "kg": 10.0, "inertia": [0.02, 0.02, 0.02], "centre": [0, 0, 60.0]}],
           "loads": [{"kind": "g", "case": "side", "vector": [10, 0, 0]}, {"kind": "torque", "case": "turn", "faces": bore, "vector": [0, 0, 100.0]}]}
    r, _ = compute(tmp_path, geo, raw)
    side, turn = r["fine"]["cases"]
    holes_x = [h["force"][0] for h in side["reactions"][0]["holes"]]
    assert sum(holes_x) == pytest.approx(-98.0665 * r["mass"]["kg"], rel=1e-4)
    # four equal bolts share the torque: 100 N·m on a circle of 40·sqrt(2) mm
    for h in turn["reactions"][0]["holes"]:
        assert math.hypot(*h["force"][:2]) == pytest.approx(100e3 / 4 / (40 * math.sqrt(2)), rel=0.05)
    assert r["upper_bound"] == ["Support 1", "Mass 1"]
    # a yielding flange lowers the first mode
    raw["supports"][0]["k"] = [2e4, 2e4, 2e4]
    soft, _ = compute(tmp_path, geo, raw)
    assert soft["fine"]["modes"][0]["hz"] < 0.8 * r["fine"]["modes"][0]["hz"] and soft["upper_bound"] == ["Mass 1"]


def two_blocks():
    a = cq.Assembly()
    a.add(cq.Workplane("XY").box(100, 20, 10, centered=False), name="Lower")
    a.add(cq.Workplane("XY").box(50, 20, 10, centered=False).translate((50, 0, 10)), name="Upper")
    return a


def test_a_hole_written_as_two_half_cylinders_is_one_bolt(tmp_path):
    ring = cq.Workplane("XY").rect(60, 60).moveTo(5, 0).threePointArc((0, 5), (-5, 0)).threePointArc((0, -5), (5, 0)).close().extrude(6, clean=False)
    geo = read(tmp_path, step(tmp_path, ring))
    halves = pick(geo, type="cylinder", hole=True)
    assert len(halves) == 2
    support = {"kind": "bolts", "faces": halves, "hold": "both", "seat_d": 16.0, "end": "both"}
    assert setup.holes(support, geo) == [halves]
    r, _ = compute(tmp_path, geo, {"bodies": [{"material": ALU}], "supports": [support], "modes": 0, "mesh": {"size": 5.0},
                                   "loads": [{"kind": "force", "faces": pick(geo, normal=(1, 0, 0)), "vector": [0, 0, -100.0]}]})
    row = r["fine"]["cases"][0]["reactions"][0]
    assert len(row["holes"]) == 1 and row["holes"][0]["force"][2] == pytest.approx(100.0, rel=1e-6)


def test_two_bodies_are_one_piece_unless_a_joint_says_otherwise(tmp_path):
    geo = read(tmp_path, step(tmp_path, two_blocks()))
    assert [b["name"] for b in geo["bodies"]] == ["Lower", "Upper"]
    wall, end = pick(geo, normal=(-1, 0, 0), at=(0, 0.0)), pick(geo, normal=(1, 0, 0), at=(0, 100.0), body=0)
    raw = {"bodies": [{"material": STEEL}, {"material": ALU}], "supports": [{"kind": "fixed", "faces": wall}], "modes": 1, "mesh": {"size": 7.0},
           "loads": [{"kind": "force", "faces": end, "vector": [0, 0, -100.0]}]}
    one, _ = compute(tmp_path, geo, raw)
    raw["joints"] = [{"a": 0, "b": 1, "k": [1e4, 1e4, 1e4]}]
    soft, _ = compute(tmp_path, geo, raw)
    assert soft["fine"]["cases"][0]["u"] > 1.02 * one["fine"]["cases"][0]["u"]
    assert one["balance"] < 1e-6 and soft["balance"] < 1e-6
    assert len(soft["fine"]["cases"][0]["joints"]) == 1
    raw["joints"] = [{"a": 0, "b": 1, "k": [0, 0, 0]}]
    with pytest.raises(child.ChildError, match="Nothing holds the body Upper"):
        compute(tmp_path, geo, raw)


def test_faces_are_found_again_in_a_new_revision(tmp_path):
    old = read(tmp_path, step(tmp_path, plate()))
    holes = [f["id"] for f in old["faces"] if f.get("hole") and f["radius"] < 5]
    top = pick(old, normal=(0, 0, 1))
    picks = [faces.signature(old, i) for i in holes + top]
    assert all(m["state"] == "same" and m["face"] == i for m, i in zip(faces.match(picks, old), holes + top))
    # the same part written again, then a thicker plate with the holes 2 mm further out, then one without the holes
    again = read(tmp_path, step(tmp_path, plate()))
    assert {m["state"] for m in faces.match(picks, again)} == {"same"}
    new = read(tmp_path, step(tmp_path, plate(holes=42.0, thick=12.0)))
    got = faces.match(picks, new)
    assert {m["state"] for m in got} == {"changed"}
    for s, m in zip(picks, got):
        f = new["faces"][m["face"]]
        assert f["type"] == s["type"] and all(a * b >= -1e-6 for a, b in zip(f["centre"][:2], s["centre"][:2]))
    bare = read(tmp_path, step(tmp_path, cq.Workplane("XY").box(120, 120, 10)))
    got = faces.match(picks, bare)
    assert [m["state"] for m in got[:4]] == ["lost"] * 4 and got[4]["state"] == "changed"


def test_two_equal_candidates_are_never_guessed():
    f = lambda i, x: {"id": i, "body": 0, "type": "plane", "area": 100.0, "centre": [x, 0, 0], "box": [x, -5, -5, x, 5, 5], "normal": [1, 0, 0]}
    geo = {"bodies": [{"name": "A"}], "diagonal": 100.0, "faces": [f(0, 1.0), f(1, -1.0)]}
    s = {**f(9, 0.0), "body": "A"}
    assert faces.match([s], geo)[0]["state"] == "lost"


def test_a_face_moved_with_a_longer_part_is_found_but_a_second_equal_one_stops_it():
    f = lambda i, x, a=100.0: {"id": i, "body": 0, "type": "plane", "area": a, "centre": [x, 0, 0], "box": [x, -5, -5, x, 5, 5], "normal": [1, 0, 0]}
    s = {**f(9, 60.0), "body": "A"}
    geo = {"bodies": [{"name": "A"}], "diagonal": 100.0, "faces": [f(0, 80.0)]}
    assert faces.match([s], geo)[0] == {"state": "changed", "face": 0, "moved_mm": 20.0, "area_change": 0.0}
    geo["faces"].append(f(1, 37.0))
    assert faces.match([s], geo)[0]["state"] == "lost"
    geo["faces"] = [f(0, 80.0, 60.0)]                       # moved and of another size: not the same face
    assert faces.match([s], geo)[0]["state"] == "lost"


def test_files_that_do_not_get_through(tmp_path):
    bad = tmp_path / "bad.step"
    bad.write_bytes(b"\x00\x01 not a step " * 100)
    with pytest.raises(child.ChildError):
        read(tmp_path, bad)
    bad.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
    with pytest.raises(child.ChildError):
        read(tmp_path, bad)
    good = step(tmp_path, cq.Workplane("XY").box(10, 10, 10)).read_text()
    outside = tmp_path / "outside.step"
    outside.write_text(good.replace("DATA;", "DATA;\n#9001=DOCUMENT_FILE('/etc/passwd','',$,#9002,'','');\n#9003=EXTERNALLY_DEFINED_ITEM($,$);", 1))
    with pytest.raises(child.ChildError, match="refers to other files"):
        read(tmp_path, outside)


def test_the_child_sees_no_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "secret")
    seen = {}
    real = child.subprocess.Popen

    def spy(*a, **kw):
        seen.update(kw["env"])
        return real(*a, **kw)
    monkeypatch.setattr(child.subprocess, "Popen", spy)
    read(tmp_path, step(tmp_path, cq.Workplane("XY").box(10, 10, 10)))
    assert "SOME_API_KEY" not in seen and "secret" not in seen.values()


def test_a_stopped_run_ends_its_child(tmp_path):
    with pytest.raises(child.Stopped):
        child.call("geometry", tmp_path, {"step": str(step(tmp_path, plate()))}, should_stop=lambda: True)


BOX = {"bodies": [{"name": "A"}], "diagonal": 20.0, "size": 2.0, "faces": [{"type": "plane"}, {"type": "cylinder", "radius": 3.0, "ends": []}]}


@pytest.mark.parametrize("change,text", [
    ({"supports": []}, "Nothing holds the part"),
    ({"supports": [{"kind": "fixed", "faces": [7]}]}, "not in this part"),
    ({"supports": [{"kind": "fixed", "faces": []}]}, "no face is picked"),
    ({"supports": [{"kind": "bolts", "faces": [0]}]}, "walls of the holes"),
    ({"supports": [{"kind": "bolts", "faces": [1], "seat_d": 5}]}, "larger than the hole"),
    ({"supports": [{"kind": "bolts", "faces": [1], "seat_d": 13}]}, "no flat face"),
    ({"supports": [{"kind": "fixed", "faces": [0], "k": [0, 0, 0]}]}, "without stiffness"),
    ({"loads": [{"kind": "force", "faces": [0], "vector": [0, 0, 0]}]}, "is zero"),
    ({"loads": [{"kind": "force", "faces": [0], "vector": [1, float("nan"), 0]}]}, "outside of what"),
    ({"loads": [{"kind": "temperature", "dT": 50}], "bodies": [{"material": {**STEEL, "alpha": None}}]}, "no thermal expansion"),
    ({"bodies": []}, "Every body needs a material"),
    ({"bodies": [{"material": {**STEEL, "E": 0}}]}, "modulus"),
    ({"mesh": {"size": 1e-9}}, "Mesh size"),
    ({"modes": 500}, "Modes"),
    ({"modes": 0}, "Nothing to compute"),
    ({"joints": [{"a": 0, "b": 0}]}, "two different bodies"),
])
def test_a_wrong_set_up_is_named_before_anything_runs(change, text):
    raw = {"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": [0]}], "modes": 1, **change}
    with pytest.raises(setup.SetupError, match=text):
        setup.clean(raw, BOX)
    json.dumps(raw)


def test_the_size_of_the_normal_mesh():
    assert geometry.suggested_size(4.0, 230.0) == pytest.approx(6.0)
    assert geometry.suggested_size(0.1, 1000.0) == pytest.approx(8.3)
    assert geometry.suggested_size(100.0, 100.0) == pytest.approx(8.3)
    # a simple part gets a finer start, a casting with a thousand faces does not
    assert geometry.suggested_size(10.5, 273.5, 153046.0, 16) == pytest.approx(5.4)
    assert geometry.suggested_size(14.8, 444.0, 569187.0, 998) == pytest.approx(22.0)
