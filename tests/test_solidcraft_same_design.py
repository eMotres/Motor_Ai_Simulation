"""The check of a fast copy: every form in which the program sets imported data beside the design is read back and compared."""
import copy
import json
import struct
import zipfile

import pytest

from motor_ai_sim.cad.solidcraft_build import _same_design

RECORDS = {"bodies": [{"name": "Cap", "path": ["base"], "color": [0.24705882, 0.5, 0.1]}]}
MESH = {"name": "Mask", "color": [0.95, 0.36, 0.18], "positions": [34.83635, 4.05734, 1.565, 0.1, 0.2, 0.3, 1.0, 2.0, 3.0], "triangles": [0, 1, 2]}
STORED = {"name": "stored", "features": [{"id": "a", "step": "ISO", "records": RECORDS}, {"id": "b", "meshes": [MESH]}, {"id": "c", "size": 0.95}]}


def mesh_bytes(positions, triangles):
    return (b"SCMESH01" + struct.pack("<QQ", len(positions), len(triangles)) + struct.pack("<%dd" % len(positions), *positions)
            + struct.pack("<%dI" % len(triangles), *triangles))


def packed(path, change=lambda doc, blobs: None):
    doc = copy.deepcopy(STORED)
    doc["name"] = "from the file"
    one, two = doc["features"][0], doc["features"][1]["meshes"][0]
    blobs = {"blobs/r.records": json.dumps(one["records"]).encode(), "blobs/s.step": b"ISO", "blobs/m.mesh": mesh_bytes(two["positions"], two["triangles"])}
    one.update(records=None, records_blob="blobs/r.records", step_blob="blobs/s.step")
    del one["step"]
    two.update(positions=[], triangles=[], mesh_blob="blobs/m.mesh", color=[struct.unpack("<f", struct.pack("<f", c))[0] for c in two["color"]])
    change(doc, blobs)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("document.json", json.dumps(doc))
        for name, data in blobs.items():
            z.writestr(name, data)
    return str(path)


def test_components_and_meshes_beside_the_design_are_the_same_design(tmp_path):
    before = copy.deepcopy(STORED)
    assert _same_design(STORED, packed(tmp_path / "a.sc")) is True
    assert STORED == before


def test_empty_fields_and_free_names_the_program_writes_out_are_no_difference(tmp_path):
    def change(doc, blobs):
        doc["appearances"] = {"bodies": {}}
        doc["features"][2].update(counters={}, targets=[], param_names=["d1", "d2"])
    assert _same_design(STORED, packed(tmp_path / "a.sc", change)) is True
    assert _same_design({**STORED, "appearances": {"bodies": {}}}, packed(tmp_path / "b.sc")) is True


def test_a_name_another_step_already_has_and_a_filled_field_refuse_the_copy(tmp_path):
    stored = copy.deepcopy(STORED)
    stored["features"][0]["param_names"] = ["d1"]
    own = lambda d, b: d["features"][0].update(param_names=["d1"])
    assert _same_design(stored, packed(tmp_path / "a.sc", own)) is True
    assert _same_design(stored, packed(tmp_path / "b.sc", lambda d, b: (own(d, b), d["features"][2].update(param_names=["d1"])))) is False
    assert _same_design(STORED, packed(tmp_path / "c.sc", lambda d, b: d["features"][2].update(targets=["Cap"]))) is False


@pytest.mark.parametrize("change", [
    lambda d, b: b.update({"blobs/r.records": json.dumps({"bodies": []}).encode()}),
    lambda d, b: b.update({"blobs/m.mesh": mesh_bytes([34.83636] + MESH["positions"][1:], MESH["triangles"])}),
    lambda d, b: b.update({"blobs/m.mesh": mesh_bytes(MESH["positions"], [0, 2, 1])}),
    lambda d, b: d["features"][1]["meshes"][0].update(color=[0.95, 0.36, 0.19]),
    lambda d, b: d["features"][1]["meshes"][0].update(name="Other"),
    lambda d, b: d["features"][0].update(records=RECORDS),
    lambda d, b: d["features"][1]["meshes"][0].update(positions=[1.0]),
    lambda d, b: d["features"][2].update(size=0.949999988079071),
], ids=["component", "point", "triangle", "colour", "name", "components twice", "mesh twice", "a size in single precision"])
def test_any_other_difference_refuses_the_copy(tmp_path, change):
    assert _same_design(STORED, packed(tmp_path / "a.sc", change)) is False


@pytest.mark.parametrize("data", [b"SCMESH02" + bytes(16), mesh_bytes(MESH["positions"], [0, 1, 2])[:-1], b"SC"])
def test_an_unknown_mesh_form_is_an_error(tmp_path, data):
    with pytest.raises(ValueError):
        _same_design(STORED, packed(tmp_path / "a.sc", lambda d, b: b.update({"blobs/m.mesh": data})))


def test_a_newer_file_format_and_its_marks_are_the_same_design(tmp_path):
    old = {**STORED, "format": "solidcraft/104"}

    def newer(value=True, number=108):
        return lambda d, b: (d.update(format="solidcraft/%d" % number), d["features"][2].update(exact_box_pick=value))
    assert _same_design(old, packed(tmp_path / "a.sc", newer())) is True
    assert _same_design(old, packed(tmp_path / "b.sc", newer(value=3))) is False
    assert _same_design(old, packed(tmp_path / "c.sc", newer(number=96))) is False
    assert _same_design(old, packed(tmp_path / "d.sc", lambda d, b: (newer()(d, b), d["features"][2].update(targets=["Cap"])))) is False


def test_the_sheets_may_have_a_newer_format_and_nothing_else(tmp_path):
    old = {**STORED, "format": "solidcraft/104", "drawings": [{"format": "solidcraft-drawing/36", "name": "Coil", "views": [1]}]}

    def sheet(**over):
        def change(d, b):
            d.update(format="solidcraft/108")
            b["drawings/1.json"] = json.dumps({**old["drawings"][0], "format": "solidcraft-drawing/38", **over}).encode()
        return change
    assert _same_design(old, packed(tmp_path / "a.sc", sheet())) is True
    assert _same_design(old, packed(tmp_path / "b.sc", sheet(views=[2]))) is False
    assert _same_design(old, packed(tmp_path / "c.sc", sheet(format="solidcraft-drawing/35"))) is False
    assert _same_design(old, packed(tmp_path / "d.sc", sheet(format="other/38"))) is False


def test_a_thread_drawn_on_the_surface_may_lose_its_mark_but_a_cut_one_may_not(tmp_path):
    def thread(**more):
        return {"id": "t", "type": "thread", "designation": "M5", **more}
    path = packed(tmp_path / "a.sc", lambda doc, blobs: doc["features"].append(thread()))
    assert _same_design({**STORED, "features": [*STORED["features"], thread(modeled=False)]}, path) is True
    assert _same_design({**STORED, "features": [*STORED["features"], thread(modeled=True)]}, path) is False
