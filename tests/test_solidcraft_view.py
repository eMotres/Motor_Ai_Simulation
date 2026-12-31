"""The light 3-D view of a SolidCraft model: parts, places and colours from the GLB, meshes from the OBJ."""
import json
import struct

import numpy as np
import pytest

from motor_ai_sim.cad import solidcraft_view as V

FACES = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]


def box(size, at=(0, 0, 0)):
    s = np.array(size, float) / 2
    return np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * s + at


def obj(bodies):
    out, v0, n0 = ["# test"], 1, 1
    for name, pts in bodies:
        out += ["o " + name] + ["v %r %r %r" % tuple(map(float, p)) for p in pts]
        for i, f in enumerate(FACES):
            n = np.cross(pts[f[1]] - pts[f[0]], pts[f[2]] - pts[f[0]])
            out.append("vn %r %r %r" % tuple(map(float, n / np.linalg.norm(n))))
            for t in ((f[0], f[1], f[2]), (f[0], f[2], f[3])):
                out.append("f " + " ".join("%d//%d" % (k + v0, i + n0) for k in t))
        v0, n0 = v0 + 8, n0 + 6
    return "\n".join(out).encode()


def glb():
    """A plate, and one pin used twice: in place and turned by 90 degrees about Z at x = 20."""
    plate, pin = box((40, 40, 2)), box((1, 2, 3))
    blob = plate.astype("<f4").tobytes() + pin.astype("<f4").tobytes()
    turned = [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 20, 0, 5, 1]
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0])], materials=[dict(name="steel"), dict(name="copper")],
               nodes=[dict(name="m", children=[1, 2, 3], scale=[.001] * 3, rotation=[-2 ** -.5, 0, 0, 2 ** -.5]),
                      dict(name="Plate:1", children=[4]), dict(name="Pin:1", children=[5]), dict(name="Pin:2", children=[6], matrix=turned),
                      dict(name="Body1", mesh=0), dict(name="Body2", mesh=1), dict(name="Body2", mesh=1)],
               meshes=[dict(name="Body1", primitives=[dict(attributes=dict(POSITION=0), material=0)]),
                       dict(name="Body2", primitives=[dict(attributes=dict(POSITION=1), material=1)])],
               accessors=[dict(bufferView=i, componentType=5126, count=8, type="VEC3") for i in (0, 1)],
               bufferViews=[dict(buffer=0, byteOffset=96 * i, byteLength=96) for i in (0, 1)], buffers=[dict(byteLength=192)])
    return V.write_glb(doc, blob)


BODIES = [("Body1", box((40, 40, 2))), ("Body2", box((1, 2, 3))), ("Body2 (Pin:2)", box((2, 1, 3), (20, 0, 5)))]


def test_parts_places_names_and_colours_stay():
    data, info = V.light_view(glb(), obj(BODIES), obj(BODIES))
    assert info == dict(bodies=3, meshes=2, triangles=36)
    doc, blob = V.read_glb(data)
    assert struct.unpack_from("<I", data, 8)[0] == len(data)
    parts = [n for n in doc["nodes"] if "mesh" in n]
    assert [n["extras"]["label"] for n in parts] == ["Plate:1", "Pin:1", "Pin:2"]
    assert [doc["meshes"][n["mesh"]]["primitives"][0]["material"] for n in parts] == [0, 1, 1]
    assert ["ownEdges" in n["extras"] for n in parts] == [False, True, True]          # the small ones only
    for n, (_, pts) in zip(parts, BODIES):
        a = doc["accessors"][doc["meshes"][n["mesh"]]["primitives"][0]["attributes"]["POSITION"]]
        p = np.frombuffer(blob, "<f4", a["count"] * 3, doc["bufferViews"][a["bufferView"]]["byteOffset"]).reshape(-1, 3)
        m = np.array(n["matrix"]).reshape(4, 4).T
        w = p @ m[:3, :3].T + m[:3, 3]
        assert np.allclose(np.r_[w.min(0), w.max(0)], np.r_[pts.min(0), pts.max(0)], atol=1e-5)


def test_a_body_with_two_colours_keeps_both():
    doc, blob = V.read_glb(glb())
    pin = box((1, 2, 3))
    front, rest = np.array(FACES[:1]), np.array(FACES[1:])
    two = [dict(attributes=dict(POSITION=1), indices=2 + i, material=c, mode=4) for i, c in enumerate((0, 1))]
    raw = [np.concatenate([f[:, [0, 1, 2]], f[:, [0, 2, 3]]]).astype(k).tobytes() for f, k in ((front, "<u2"), (rest, "<u4"))]
    at = len(blob)
    for r, kind, n in zip(raw, (5123, 5125), (6, 30)):
        doc["bufferViews"].append(dict(buffer=0, byteOffset=at, byteLength=len(r)))
        doc["accessors"].append(dict(bufferView=len(doc["bufferViews"]) - 1, componentType=kind, count=n, type="SCALAR"))
        at += len(r)
    doc["buffers"][0]["byteLength"] = at
    doc["meshes"][1]["primitives"] = two
    data, info = V.light_view(V.write_glb(doc, blob + b"".join(raw)), obj(BODIES), obj(BODIES))
    assert info == dict(bodies=3, meshes=2, triangles=36)
    out, bin_ = V.read_glb(data)
    plate, *pins = [n for n in out["nodes"] if "mesh" in n]
    assert pins[0]["mesh"] == pins[1]["mesh"] and [n["extras"]["label"] for n in pins] == ["Pin:1", "Pin:2"]
    colours = out["meshes"][pins[0]["mesh"]]["primitives"]
    assert [p["material"] for p in colours] == [0, 1] and [out["accessors"][p["indices"]]["count"] for p in colours] == [6, 30]
    a = out["accessors"][colours[1]["attributes"]["POSITION"]]
    p = np.frombuffer(bin_, "<f4", a["count"] * 3, out["bufferViews"][a["bufferView"]]["byteOffset"]).reshape(-1, 3)
    assert np.allclose(p, pin)
    before = V.read_glb(V.light_view(glb(), obj(BODIES), obj(BODIES))[0])[0]
    assert out["meshes"][plate["mesh"]] == before["meshes"][0] and len(out["meshes"][plate["mesh"]]["primitives"]) == 1


def test_the_box_of_the_whole_view_is_in_mm_with_z_up():
    doc, _ = V.read_glb(V.light_view(glb(), obj(BODIES))[0])
    root = doc["nodes"][doc["scenes"][0]["nodes"][0]]
    assert "matrix" not in root and "scale" not in root and "rotation" not in root


MOVED = [BODIES[0], ("Body2", box((1, 2, 3), (9, 0, 0))), BODIES[2]]


@pytest.mark.parametrize("bodies", [BODIES[:2], MOVED])
def test_another_model_is_refused(bodies):
    with pytest.raises(V.ViewError):
        V.light_view(glb(), obj(bodies))


def test_not_a_glb():
    with pytest.raises(V.ViewError):
        V.read_glb(json.dumps({}).encode() * 20)


FAKE_CLI = """import sys, pathlib
a = sys.argv[1:]
if a == ["--version"]:
    print("solidcraft-cli 0.78.0"); sys.exit()
if "bad" in pathlib.Path(a[a.index("--in") + 1]).read_text():
    print("a step failed", file=sys.stderr); sys.exit(1)
here = pathlib.Path(__file__).parent
if a[1].endswith("pack.json"):
    import json, zipfile
    to = json.loads(pathlib.Path(a[1]).read_text())["commands"][0]["params"]["path"]
    doc = json.loads(pathlib.Path(a[a.index("--in") + 1]).read_text())
    with zipfile.ZipFile(to, "w") as z:
        for i, f in enumerate(doc.get("features", [])):
            if "step" in f:
                f["step_blob"] = "blobs/%d.step" % i
                z.writestr(f["step_blob"], f["step"])
                f["step"] = ""
        if "drift" in doc:
            doc["drift"] += 1
        for sheet in doc.pop("drawings", []):
            if sheet.get("name") == "changed":
                sheet["scale"] = 2
            if sheet.get("name") != "lost":
                z.writestr("drawings/%s.json" % sheet["id"], json.dumps(sheet))
        z.writestr("document.json", json.dumps({**doc, "name": "source"}))
        z.writestr("cache/bodies.bin", "bodies")
    sys.exit()
for i, x in enumerate(a):
    if x == "--out":
        kind = a[i + 1].rsplit(".", 1)[1]
        sizes = "".join("--param %s\\n" % a[k + 1] for k, y in enumerate(a) if y == "--param") if kind == "step" else ""
        pathlib.Path(a[i + 1]).write_bytes((here / ("in." + kind)).read_bytes() + sizes.encode())
"""


def test_the_files_of_a_model_and_nothing_after_a_failure(tmp_path):
    import sys

    from motor_ai_sim.cad import solidcraft as SC, solidcraft_build as B
    (tmp_path / "cli.py").write_text(FAKE_CLI)
    (tmp_path / "in.glb").write_bytes(glb())
    (tmp_path / "in.obj").write_bytes(obj(BODIES))
    (tmp_path / "in.step").write_bytes(b"ISO-10303-21;")
    (tmp_path / "m.json").write_text("{}")
    (tmp_path / "bad.json").write_text("bad")
    cli = "%s %s" % (sys.executable, tmp_path / "cli.py")
    man = B.build(str(tmp_path / "m.json"), str(tmp_path / "out"), cli=cli)
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["manifest.json", "model.step", "view.glb"]
    assert (man["bodies"], man["program"], sorted(man["files"])) == (3, "0.78.0", ["model.step", "view.glb"])
    with pytest.raises(SC.SolidCraftError):
        B.build(str(tmp_path / "bad.json"), str(tmp_path / "none"), cli=cli)
    assert not (tmp_path / "none").exists()


def test_differences_are_grouped_and_a_negative_zero_is_no_difference():
    from motor_ai_sim.production import solidcraft_compare as B

    def row(i, label, vol, x=0.0):
        return dict(id="Part_%d" % i, label=label, path=[], volume=vol, bbox=[0, 0, 0, 1, 1, 1], centroid=[x, 0.0, 0.0])
    d = B.differences([row(1, "Core", 9.0), row(2, "Rotor", 5.0)], [row(1, "Stator:1", 9.0, -0.001), row(2, "Rotor:1", 4.0)])
    assert d["equal"] == 1 and d["only_new"] == [dict(name="Rotor", volume_mm3=4.0, count=1)] and len(d["only_present"]) == 1


def glb_with_faces():
    doc, blob = V.read_glb(glb())
    indices = np.array([vertex for face in FACES for triangle in ((face[0], face[1], face[2]), (face[0], face[2], face[3])) for vertex in triangle], dtype="<u2")
    raw = indices.tobytes()
    for mesh in doc["meshes"]:
        view = len(doc["bufferViews"])
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(blob), byteLength=len(raw)))
        doc["accessors"].append(dict(bufferView=view, componentType=5123, count=len(indices), type="SCALAR"))
        mesh["primitives"][0]["indices"] = len(doc["accessors"]) - 1
        blob += raw
    doc["buffers"][0]["byteLength"] = len(blob)
    return V.write_glb(doc, blob)


def test_named_fine_omission_keeps_original_glb_geometry():
    fine = obj(BODIES[1:])
    full = obj(BODIES)
    with pytest.raises(V.ViewError, match="GLB has 3 bodies, the OBJ 2"):
        V.light_view(glb_with_faces(), fine, full)
    data, info = V.light_view(glb_with_faces(), fine, full, missing_fine=("Body1",))
    assert info["bodies"] == 3
    assert info["glb_fallback_bodies"] == ["Body1"]
    doc, _ = V.read_glb(data)
    nodes = [node for node in doc["nodes"] if "mesh" in node]
    assert len(nodes) == 3
    primitive = doc["meshes"][nodes[0]["mesh"]]["primitives"][0]
    assert doc["accessors"][primitive["attributes"]["POSITION"]]["count"] == 8


def test_named_omission_must_be_exact_and_unambiguous():
    with pytest.raises(V.ViewError, match="exactly one GLB body"):
        V.light_view(glb(), obj(BODIES[:1]), missing_fine=("Body2",))
    with pytest.raises(V.ViewError, match="reported as omitted"):
        V.light_view(glb(), obj(BODIES), missing_fine=("Body1",))
    with pytest.raises(V.ViewError, match="not in the OBJ"):
        V.light_view(glb(), obj([MOVED[1], BODIES[2]]), missing_fine=("Body1",))


def test_omitted_later_instance_uses_original_shared_mesh():
    doc, blob = V.read_glb(glb_with_faces())
    doc["nodes"][6]["name"] = "Body3"
    source = V.write_glb(doc, blob)
    fine = obj(BODIES[:2])
    coarse = obj([*BODIES[:2], ("Body3", BODIES[2][1])])
    data, info = V.light_view(source, fine, coarse, missing_fine=("Body3",))
    out, _ = V.read_glb(data)
    nodes = [node for node in out["nodes"] if "mesh" in node]
    assert len(nodes) == 3 and nodes[1]["mesh"] == nodes[2]["mesh"]
    primitive = out["meshes"][nodes[1]["mesh"]]["primitives"][0]
    assert out["accessors"][primitive["attributes"]["POSITION"]]["count"] == 8
    assert info["triangles"] == 36
    assert info["glb_fallback_bodies"] == ["Body2", "Body3"]


def test_coarse_omission_uses_fine_and_unknown_omission_is_refused():
    source = glb_with_faces()
    data, info = V.light_view(source, obj(BODIES), obj(BODIES[1:]), missing_coarse=("Body1",))
    assert info["bodies"] == 3 and "glb_fallback_bodies" not in info
    doc, _ = V.read_glb(data)
    node = next(node for node in doc["nodes"] if "mesh" in node)
    primitive = doc["meshes"][node["mesh"]]["primitives"][0]
    assert doc["accessors"][primitive["attributes"]["POSITION"]]["count"] > 8
    with pytest.raises(V.ViewError, match="exactly one GLB body: Absent"):
        V.light_view(source, obj(BODIES[1:]), missing_fine=("Absent",))
    with pytest.raises(V.ViewError, match="without a coarse OBJ"):
        V.light_view(source, obj(BODIES), missing_coarse=("Body1",))
    with pytest.raises(V.ViewError, match="GLB has 3 bodies, the OBJ 4"):
        V.light_view(source, obj([*BODIES, ("Extra", box((1, 1, 1), (100, 0, 0)))]))


def test_fallback_keeps_multiple_colours_and_rejects_empty_glb_triangles():
    source, blob = V.read_glb(glb_with_faces())
    source["meshes"][0]["primitives"].append({**source["meshes"][0]["primitives"][0], "material": 1})
    missing = obj(BODIES[1:])
    data, _ = V.light_view(V.write_glb(source, blob), missing, missing, missing_fine=("Body1",), missing_coarse=("Body1",))
    out, _ = V.read_glb(data)
    node = next(node for node in out["nodes"] if "mesh" in node)
    assert [p["material"] for p in out["meshes"][node["mesh"]]["primitives"]] == [0, 1]
    source["meshes"][0]["primitives"][0]["indices"] = len(source["accessors"])
    source["accessors"].append(dict(bufferView=2, componentType=5123, count=0, type="SCALAR"))
    with pytest.raises(V.ViewError, match="Body1 has no valid GLB triangles"):
        V.light_view(V.write_glb(source, blob), missing, missing, missing_fine=("Body1",), missing_coarse=("Body1",))
