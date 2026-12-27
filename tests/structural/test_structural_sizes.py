"""The mesh of a part with bolt seats, and what happens when a size does not work.  All parts are made up."""
import sys

import cadquery as cq
import numpy as np
import pytest

from motor_ai_sim.structural import child, mesher, setup
from tests.structural.test_structural_pipeline import STEEL, read, step

Z = 390.2                                                       # not a number of single precision: the display triangles say 390.200012


def flange():
    """A flange with six holes, its flat face at ``Z``, and a tube on it that touches."""
    ring = cq.Workplane("XY", origin=(0, 0, Z)).circle(60).circle(30).extrude(12).faces("<Z").workplane().polarArray(48, 0, 360, 6).hole(8.4)
    tube = cq.Workplane("XY", origin=(0, 0, Z + 12)).circle(40).circle(32).extrude(60)
    return cq.Assembly().add(ring, name="Flange").add(tube, name="Tube")


def bolted(geo, size):
    holes = [f["id"] for f in geo["faces"] if f.get("hole") and abs(f["radius"] - 4.2) < 1e-6]
    assert len(holes) == 6
    end = int(np.argmin([e["centre"][2] for e in geo["faces"][holes[0]]["ends"]]))
    return setup.clean({"bodies": [{"material": STEEL}] * 2, "modes": 1, "mesh": {"size": size},
                        "supports": [{"kind": "bolts", "faces": holes, "hold": "seat", "seat_d": 16.0, "end": end}],
                        "loads": [{"kind": "g", "vector": [10.0, 0, 0]}]}, geo)


@pytest.mark.parametrize("size", [9.0, 14.0])
def test_a_bolt_seat_lies_on_its_plane_and_cuts_no_layer_into_the_part(tmp_path, size):
    geo = read(tmp_path, step(tmp_path, flange()))
    st = bolted(geo, size)
    off = [min(abs(e["centre"][2] - Z) for e in geo["faces"][i]["ends"]) for i in st["supports"][0]["faces"]]
    assert len(off) == 6 and 1e-6 < max(off) < 1e-3                               # the reason for the repair: the centre that comes in is beside the plane
    child.call("mesh", tmp_path, {"geometry": geo, "setup": st})
    d = np.load(tmp_path / "fine.npz")
    P = d["nodes"][d["tets"][:, :4]]
    vol = np.einsum("ij,ij->i", np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), P[:, 3] - P[:, 0])
    assert (vol / np.linalg.norm(P[:, 1:] - P[:, :1], axis=2).max(axis=1) ** 3).min() > 1e-4      # no tetrahedron without a volume
    assert set(d["tri_seat"].tolist()) == {-1, 0, 1, 2, 3, 4, 5}
    r = child.call("solve", tmp_path, {"geometry": geo, "setup": st})["result"]
    assert r["fine"]["modes"][0]["hz"] > 100


class _Faces:
    """The faces of a model gmsh would be asked about: 1 is a plane at ``Z``, 2 a tube, 3 a free surface that bows between any points one asks."""
    def getType(self, dim, tag):
        assert dim == 2
        return {1: "Plane", 2: "Cylinder", 3: "BSpline surface"}[tag]

    def getParametrizationBounds(self, _dim, _tag):
        return [0.0, 0.0], [1.0, 1.0]

    def getValue(self, _dim, tag, uv):
        uv = np.reshape(uv, (-1, 2))
        z = np.full(len(uv), Z) if tag != 2 else Z + np.sin(uv[:, 0])
        return np.column_stack([5 + 90 * uv[:, 0], 7 + 90 * uv[:, 1], z]).ravel()

    def getNormal(self, _tag, _uv):
        return [0.0, 0.0, 2.0]


GMSH = type("G", (), {"model": _Faces()})


def seat(gap, face=11, at=48.0):
    return {"centre": [at, 0.0, Z + gap], "axis": [0.0, 1e-7, -1.0], "radius": 8.0, "face": face}


@pytest.mark.parametrize("gap", [1.2e-5, -0.0099])
def test_the_mesher_itself_puts_a_seat_on_the_plane_of_its_face(gap):
    [flat] = mesher._on_their_planes(GMSH, [seat(gap)], {1: 11, 2: 12})
    assert flat["centre"] == pytest.approx([48.0, 0.0, Z], abs=1e-9) and flat["axis"] == [0.0, 0.0, -1.0] and flat["radius"] == 8.0   # the side is kept


@pytest.mark.parametrize("wrong,text", [(seat(0.35), "0.35 mm away from the flat face"), (seat(-0.02), "0.02 mm away from the flat face"),
                                        (seat(0.0, face=12), "does not stand on a flat face"), (seat(0.0, face=13), "does not stand on a flat face"),
                                        (seat(0.0, face=14), "does not stand on a flat face")])
def test_a_seat_that_is_not_at_its_flat_face_is_refused_and_not_moved(wrong, text):
    with pytest.raises(mesher.MeshingError, match=r"^The ring under the bolt at 48, 0, 390\.\d mm .*%s.*Wall of the hole" % text) as e:
        mesher._on_their_planes(GMSH, [wrong], {1: 11, 2: 12, 3: 14})
    assert e.value.sizes == ()                                                    # another mesh size does not help and is not tried


def test_the_place_along_the_plane_does_not_widen_the_tolerance():
    """40 m away sideways: single precision there says nothing about the height above the plane."""
    with pytest.raises(mesher.MeshingError, match="away from the flat face"):
        mesher._on_their_planes(GMSH, [seat(0.0115, at=40000.0)], {1: 11})


@pytest.mark.parametrize("gap,held", [(0.0195, True), (0.0205, False)])
def test_far_along_the_normal_the_tolerance_ends_at_0_02_mm(monkeypatch, gap, held):
    far = 30000.0                                                                  # 0.01 + 0.03 mm of rounding, cut at 0.02
    monkeypatch.setattr(_Faces, "getValue", lambda *_a: [50.0, 52.0, far])
    s = {**seat(0.0), "centre": [48.0, 0.0, far + gap]}
    if held:
        assert mesher._on_their_planes(GMSH, [s], {1: 11})[0]["centre"][2] == pytest.approx(far, abs=1e-9)
    else:
        with pytest.raises(mesher.MeshingError, match="away from the flat face"):
            mesher._on_their_planes(GMSH, [s], {1: 11})


def test_a_seat_beside_its_face_stops_the_run_with_words(tmp_path):
    geo = read(tmp_path, step(tmp_path, flange()))
    st = bolted(geo, 14.0)
    for i in st["supports"][0]["faces"]:
        for e in geo["faces"][i]["ends"]:
            e["centre"][2] += 0.5
    with pytest.raises(child.ChildError, match=r"^The ring under the bolt at .* is 0\.5 mm away from the flat face it belongs to"):
        child.call("mesh", tmp_path, {"geometry": geo, "setup": st})


def test_meshing_has_one_thread_and_the_other_steps_what_they_are_given(monkeypatch, tmp_path):
    seen = {}
    real = child.subprocess.Popen

    def look(cmd, **kw):
        seen[cmd[3]] = {k: v for k, v in kw["env"].items() if "THREADS" in k}
        return real([sys.executable, "-c", "pass"], **kw)
    monkeypatch.setattr(child.subprocess, "Popen", look)
    for what in ("mesh", "solve"):
        with pytest.raises(child.ChildError):
            child._one(what, tmp_path, _task(), threads=4)
    assert len(seen["mesh"]) == 4 and set(seen["mesh"].values()) == {"1"} and set(seen["solve"].values()) == {"4"}


def _task(size=23.0):
    return {"setup": {"mesh": {"size": size}}}


def _works_with(*good, sizes=None):
    asked = []

    def one(step_, _folder, task, **_kw):
        size = task["setup"]["mesh"]["size"]
        asked.append(size)
        if size in good:
            return {"ok": True, "meshes": {"fine": {"size": size}}}
        raise child.ChildError("The body Housing gets folded elements with a size of %g mm" % size, mesher.neighbours(size) if sizes is None else sizes)
    return one, asked


def test_a_size_is_proposed_only_after_it_was_tried(monkeypatch, tmp_path):
    one, asked = _works_with(19.2)
    monkeypatch.setattr(child, "_one", one)
    task = _task()
    with pytest.raises(child.ChildError) as e:
        child.call("mesh", tmp_path, task)
    assert str(e.value) == ("The body Housing gets folded elements with a size of 23 mm. 19.2 mm works for this part (tried): "
                            "set it as the mesh size and run again")
    assert asked == [23.0, 27.6, 19.2] and task == _task()                        # and the run did not go on with another size


def test_when_no_neighbour_works_the_message_names_what_was_tried(monkeypatch, tmp_path):
    one, asked = _works_with()
    monkeypatch.setattr(child, "_one", one)
    with pytest.raises(child.ChildError, match=r"23 mm\. 27\.6 and 19\.2 and 33\.4 mm were tried as well and do not work either"):
        child.call("mesh", tmp_path, _task())
    assert len(asked) == 4


def test_another_size_is_not_tried_where_it_cannot_help(monkeypatch, tmp_path):
    one, asked = _works_with(sizes=())
    monkeypatch.setattr(child, "_one", one)
    with pytest.raises(child.ChildError, match="23 mm$"):
        child.call("mesh", tmp_path, _task())
    assert asked == [23.0]


def test_a_mesher_that_dies_names_the_body_and_the_size(monkeypatch, tmp_path):
    real = child.subprocess.Popen
    die = "import os, pathlib; pathlib.Path('mesh.at').write_text('Housing'); os._exit(134)"
    monkeypatch.setattr(child.subprocess, "Popen", lambda cmd, **kw: real([sys.executable, "-c", die], **kw))
    with pytest.raises(child.ChildError, match=r"^The body Housing could not be meshed with a size of 23 mm: the mesher stopped \(134\)$") as e:
        child._one("mesh", tmp_path, _task())
    assert e.value.sizes == (27.6, 19.2, 33.4)


def test_too_many_points_propose_a_coarser_size(tmp_path):
    geo = read(tmp_path, step(tmp_path, cq.Workplane("XY").box(60, 60, 10)))
    wall = next(f["id"] for f in geo["faces"] if f["normal"] == [-1.0, 0.0, 0.0] or f["normal"][0] < -0.99)
    st = setup.clean({"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": [wall]}], "modes": 1, "mesh": {"size": 2.0}}, geo)
    with pytest.raises(child.ChildError, match=r"A size of 2 mm gives about \d+ thousand points; the limit is 5 thousand\. .* mm works for this part \(tried\)"):
        child.call("mesh", tmp_path, {"geometry": geo, "setup": st, "max_nodes": 5000})
