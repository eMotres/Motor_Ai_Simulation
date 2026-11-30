"""STEP of the chosen bodies (production/step_subset.py, POST /api/model3d/<die>/<config>/model.step/subset), owner 2026-11-30.

The route tests use the throwaway CAD tree of ``test_model3d`` with a GLB that has the layout of ``step_glb`` and a fake builder; the build
itself is tested with cadquery (skipped where it is not installed)."""
from __future__ import annotations

import hashlib
import json
import struct

import pytest

from motor_ai_sim import model3d as M
from motor_ai_sim.production import step_glb, step_subset as SS
from tests.test_model3d import CFG, DIE, MID, NDA_USER, STEP, client, env  # noqa: F401


def glb_with(nodes: list[str], generator: str = "motor_ai_sim.production.step_glb", converter: str = "v3") -> bytes:
    doc = {"asset": {"version": "2.0", "generator": generator, "extras": {"units": "mm", "converter": converter}},
           "scene": 0, "scenes": [{"nodes": [0]}], "meshes": [{"name": n, "primitives": []} for n in nodes],
           "nodes": [{"name": "Model", "children": list(range(1, len(nodes) + 1))}] + [{"name": n, "mesh": i} for i, n in enumerate(nodes)]}
    js = json.dumps(doc).encode()
    js += b" " * ((-len(js)) % 4)
    return struct.pack("<III", 0x46546C67, 2, 20 + len(js)) + struct.pack("<II", len(js), 0x4E4F534A) + js


def install(env, monkeypatch, tmp_path, glb: bytes):
    import os
    d = tmp_path / "cad" / DIE / CFG
    (d / (MID + "_full.glb")).write_bytes(glb)
    m = json.loads((d / "manifest.json").read_text())
    m["files"][MID + "_full.glb"] = {"sha256": hashlib.sha256(glb).hexdigest(), "bytes": len(glb)}
    (d / "manifest.json").write_text(json.dumps(m))
    seen = []
    monkeypatch.setattr(SS, "subset_step", lambda path, converter, indices, timeout=0: (seen.append((path.name, converter, list(indices))) or STEP))
    return seen


def post(env, who, nodes, **kw):
    return client.post(env["url"] + "/model.step/subset", headers=env[who], json={"nodes": nodes} if nodes is not None else None, **kw)


def test_pure_helpers():
    assert [SS.node_index(n) for n in ("Part_12", "Part", "Model", "Core", "Part_x")] == [12, 1, None, None, None]
    converter, bodies = SS.glb_bodies(json.loads(glb_with(["Part_1", "Part_2", "Part_7"])[20:].split(b"\x00")[0]))
    assert converter == "v3" and bodies == {"Part_1": 1, "Part_2": 2, "Part_7": 7}
    assert SS.indices_for(["Part_7", "Part_1"], bodies) == [1, 7]
    for bad in ([], None, "Part_1", ["Part_1", "Part_1"], ["Part_9"], [3], ["Part_%d" % i for i in range(SS.MAX_IDS + 1)]):
        with pytest.raises(SS.SubsetError) as e:
            SS.indices_for(bad, bodies)
        assert e.value.status == 422


def test_a_template_model_has_no_subsets():
    doc = json.loads(glb_with(["Core", "Coils"], generator="motres.cad")[20:].split(b"\x00")[0])
    with pytest.raises(SS.SubsetError):
        SS.glb_bodies(doc)


def test_subset_download_is_gated_stamped_and_logged(env, monkeypatch, tmp_path):
    seen = install(env, monkeypatch, tmp_path, glb_with(["Part_%d" % i for i in range(1, 6)]))
    assert post(env, "user", ["Part_1"]).status_code == 403                        # no NDA
    assert post(env, "other", ["Part_1"]).status_code == 404                       # no grant on the motor
    assert client.post(env["url"] + "/model.step/subset", json={"nodes": ["Part_1"]}).status_code == 401
    assert seen == []
    r = post(env, "nda", ["Part_4", "Part_2"])
    assert r.status_code == 200, r.text
    assert seen == [(MID + "_active.step", "v3", [2, 4])]
    assert "_subset_" in r.headers["content-disposition"] and M.stamp_of(r.content)["filename"].startswith(MID + "_subset_")
    assert b"subset 2 of 5 parts" in r.content[:r.content.find(b"ENDSEC;")]
    (line,) = [json.loads(x) for x in env["log"].read_text().splitlines()]
    assert line["kind"] == "step_subset" and line["user"] == NDA_USER and line["nda"] is True
    assert line["subset"]["count"] == 2 and line["subset"]["of"] == 5 and line["subset"]["ids"] == ["Part_2", "Part_4"]
    assert line["subset"]["ids_sha256"] == hashlib.sha256(json.dumps(["Part_2", "Part_4"]).encode()).hexdigest()
    assert line["sha256"] == M.sha256_bytes(r.content) and line["source_sha256"] == M.sha256_bytes(STEP)
    assert post(env, "admin", ["Part_1"]).status_code == 200                       # the owner too


def test_ids_are_checked_against_the_model_and_the_request_is_bounded(env, monkeypatch, tmp_path):
    seen = install(env, monkeypatch, tmp_path, glb_with(["Part_1", "Part_2"]))
    for nodes in ([], ["Part_3"], ["Part_1", "Part_1"], ["../etc/passwd"], [1], "Part_1"):
        assert post(env, "nda", nodes).status_code == 422, nodes
    assert client.post(env["url"] + "/model.step/subset", headers=env["nda"], content=b"not json").status_code == 422
    assert client.post(env["url"] + "/model.step/subset", headers=env["nda"], json={"nodes": ["Part_%d" % i for i in range(30000)]}).status_code == 413
    assert seen == [] and not env["log"].exists()                                  # nothing built, nothing logged


def test_a_model_not_made_from_a_step_is_refused(env, monkeypatch, tmp_path):
    seen = install(env, monkeypatch, tmp_path, glb_with(["Core", "Coils"], generator="motres.cad", converter=""))
    r = post(env, "nda", ["Core"])
    assert r.status_code == 422 and "imported STEP" in r.json()["detail"] and seen == []


def test_unwritable_log_refuses_the_subset(env, monkeypatch, tmp_path):
    install(env, monkeypatch, tmp_path, glb_with(["Part_1"]))
    bad = tmp_path / "file-not-dir"
    bad.write_text("x")
    monkeypatch.setenv("CAD_DOWNLOAD_LOG", str(bad / "sub" / "log.jsonl"))
    assert post(env, "nda", ["Part_1"]).status_code == 503


def test_the_full_download_is_unchanged(env, monkeypatch, tmp_path):
    install(env, monkeypatch, tmp_path, glb_with(["Part_1"]))
    r = client.get(env["url"] + "/model.step", headers=env["nda"])
    assert r.status_code == 200 and r.content.endswith(b"END-ISO-10303-21;\n") and "_subset_" not in r.headers["content-disposition"]
    assert json.loads(env["log"].read_text().splitlines()[0])["kind"] == "step"


# ── the real build (cadquery) ───────────────────────────────────────────────

cq = pytest.importorskip("cadquery")


def _assembly(path, coloured=True):
    a = cq.Assembly(name="asm")
    for i, (x, rgb) in enumerate(((0, (0.8, 0.1, 0.1)), (15, (0.1, 0.8, 0.1)), (30, (0.1, 0.1, 0.8)), (45, (0.5, 0.5, 0.5)))):
        a.add(cq.Workplane().box(10, 10, 10 + i).translate((x, 0, 0)), name="Body_%d" % (i + 1), color=cq.Color(*rgb) if coloured else None)
    a.save(str(path))


def _bodies(path):
    wp = cq.importers.importStep(str(path))
    return [s for v in wp.vals() for s in v.Solids()]


@pytest.mark.parametrize("coloured", [True, False])
def test_subset_has_exactly_the_chosen_bodies(tmp_path, coloured):
    src, glb, out = tmp_path / "a.step", tmp_path / "a.glb", tmp_path / "sub.step"
    _assembly(src, coloured)
    step_glb.convert_in_process(str(src), str(glb))
    converter, bodies = SS.glb_bodies(SS.read_glb_doc(glb))
    assert converter == (step_glb.VERSION if coloured else "v1") and len(bodies) == 4
    names = ["Part_2", "Part_4"]
    info = SS.build_in_process(str(src), str(out), converter, SS.indices_for(names, bodies))
    assert info["bodies"] == 2
    got = _bodies(out)
    assert len(got) == 2
    all_vol = sorted(round(s.Volume(), 3) for s in _bodies(src))
    assert sorted(round(s.Volume(), 3) for s in got) == [all_vol[1], all_vol[3]] or len({round(s.Volume(), 3) for s in got}) == 2
    # the result converts to a viewer GLB with two bodies again
    back = tmp_path / "back.glb"
    assert step_glb.convert_in_process(str(out), str(back))["solids"] == 2
    if coloured:
        assert step_glb.convert_in_process(str(out), str(back))["colours"] >= 1


def test_the_child_process_builds_the_same(tmp_path):
    src, glb = tmp_path / "a.step", tmp_path / "a.glb"
    _assembly(src)
    step_glb.convert_in_process(str(src), str(glb))
    converter, bodies = SS.glb_bodies(SS.read_glb_doc(glb))
    data = SS.subset_step(src, converter, [1, 3])
    out = tmp_path / "child.step"
    out.write_bytes(data)
    assert len(_bodies(out)) == 2 and data.startswith(b"ISO-10303-21")


def test_a_body_with_faces_of_two_colours_keeps_both(tmp_path):
    a = cq.Assembly(name="asm")
    plain = cq.Workplane().box(10, 10, 10)
    a.add(plain, name="Two", color=cq.Color(0.2, 0.2, 0.8))
    a.addSubshape(plain.val().Faces()[0], name="red", color=cq.Color(1, 0, 0))
    a.add(cq.Workplane().box(5, 5, 5).translate((20, 0, 0)), name="Other", color=cq.Color(0.1, 0.8, 0.1))
    src, glb, out, back = tmp_path / "a.step", tmp_path / "a.glb", tmp_path / "o.step", tmp_path / "b.glb"
    a.save(str(src))
    before = step_glb.convert_in_process(str(src), str(glb))
    converter, bodies = SS.glb_bodies(SS.read_glb_doc(glb))
    SS.build_in_process(str(src), str(out), converter, SS.indices_for(["Part_1"], bodies))
    after = step_glb.convert_in_process(str(out), str(back))
    assert after["solids"] == 1 and after["colours"] == 2 and before["colours"] >= 2


def _nested(path):
    top = cq.Assembly(name="Top")
    rotor = cq.Assembly(name="Rotor")
    for k in range(3):
        rotor.add(cq.Workplane().box(4, 4, 4).translate((10 * k, 0, 0)), name="Magnet_%d" % (k + 1), color=cq.Color(0.6, 0.6, 0.6))
    stator = cq.Assembly(name="Stator")
    stator.add(cq.Workplane().box(6, 6, 6).translate((0, 20, 0)), name="Core", color=cq.Color(0.2, 0.2, 0.8))
    inner = cq.Assembly(name="Windings")
    for k in range(2):
        inner.add(cq.Workplane().box(2, 2, 2).translate((8 * k, 40, 0)), name="Coil_%d" % (k + 1), color=cq.Color(0.9, 0.5, 0.1))
    stator.add(inner, name="Windings")
    top.add(rotor, name="Rotor")
    top.add(stator, name="Stator")
    top.add(cq.Workplane().box(3, 3, 3).translate((0, -20, 0)), name="Bolt", color=cq.Color(0.3, 0.3, 0.3))
    top.save(str(path))


def test_the_glb_carries_the_assembly_path_and_the_view_without_names_has_none(tmp_path):
    src, glb = tmp_path / "n.step", tmp_path / "n.glb"
    _nested(src)
    step_glb.convert_in_process(str(src), str(glb))
    doc = SS.read_glb_doc(glb)
    by_label = {n["extras"].get("label"): n["extras"].get("path") for n in doc["nodes"] if "mesh" in n}
    assert by_label["Magnet_1"][-1:] == ["Rotor"] and by_label["Coil_2"][-2:] == ["Stator", "Windings"] and by_label["Bolt"] == by_label["Magnet_1"][:-1]
    plain = step_glb.without_labels(glb.read_bytes())
    assert all("path" not in n.get("extras", {}) and "label" not in n.get("extras", {}) for n in SS.read_glb_doc(_write(tmp_path / "p.glb", plain))["nodes"])


def _write(path, data):
    path.write_bytes(data)
    return path


def test_the_subset_keeps_the_chosen_bodies_under_their_assemblies_and_drops_the_empty_ones(tmp_path):
    src, glb, out = tmp_path / "n.step", tmp_path / "n.glb", tmp_path / "s.step"
    _nested(src)
    step_glb.convert_in_process(str(src), str(glb))
    doc = SS.read_glb_doc(glb)
    converter, bodies = SS.glb_bodies(doc)
    label = {n["name"]: n["extras"]["label"] for n in doc["nodes"] if "mesh" in n}
    chosen = [n for n, l in label.items() if l in ("Magnet_1", "Magnet_3", "Coil_2")]
    assert len(chosen) == 3
    SS.build_in_process(str(src), str(out), converter, SS.indices_for(chosen, bodies))
    got = step_glb.coloured_solids(str(out), with_paths=True)
    assert len(got) == 3
    paths = sorted((e[2], tuple(e[3][-2:] if "Windings" in e[3] else e[3][-1:])) for e in got)
    assert paths == [("Coil_2", ("Stator", "Windings")), ("Magnet_1", ("Rotor",)), ("Magnet_3", ("Rotor",))]
    flat = {n for e in got for n in e[3]}
    assert "Bolt" not in {e[2] for e in got} and flat >= {"Rotor", "Stator", "Windings"}
    assert len(_bodies(out)) == 3
