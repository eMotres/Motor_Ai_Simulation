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
    off = [abs(s["centre"][2] - Z) for s in setup.seats(st, geo)]
    assert len(off) == 6 and 1e-6 < max(off) < 1e-3                               # the reason for the repair: the centre that comes in is beside the plane
    child.call("mesh", tmp_path, {"geometry": geo, "setup": st})
    d = np.load(tmp_path / "fine.npz")
    P = d["nodes"][d["tets"][:, :4]]
    vol = np.einsum("ij,ij->i", np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), P[:, 3] - P[:, 0])
    assert (vol / np.linalg.norm(P[:, 1:] - P[:, :1], axis=2).max(axis=1) ** 3).min() > 1e-4      # no tetrahedron without a volume
    assert set(d["tri_seat"].tolist()) == {-1, 0, 1, 2, 3, 4, 5}
    r = child.call("solve", tmp_path, {"geometry": geo, "setup": st})["result"]
    assert r["fine"]["modes"][0]["hz"] > 100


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
