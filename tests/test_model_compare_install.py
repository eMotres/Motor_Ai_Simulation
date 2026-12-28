"""Which solids changed between two versions of the assembly model (owner 2026-12-04): the matching (pure), the installer on a small synthetic STEP pair, the
change-list route and the model list.  No FEM; the STEPs are boxes built with cadquery in the test."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from motor_ai_sim.production import model_compare as C


def row(i, label, path=("Asm",), volume=1000.0, size=(10, 10, 10), at=(0, 0, 0)):
    h = [s / 2 for s in size]
    return {"id": "Part_%d" % i, "label": label, "path": list(path), "volume": volume,
            "bbox": [at[0] - h[0], at[1] - h[1], at[2] - h[2], at[0] + h[0], at[1] + h[1], at[2] + h[2]], "centroid": list(at)}


def test_unchanged_changed_added_removed_and_the_repeated_names_group():
    old = [row(1, "Shaft"), row(2, "FR4 disc", at=(0, 0, 1)), row(3, "FR4 disc", at=(0, 0, 2)), row(4, "Magnet", at=(5, 0, 0)), row(5, "Old bracket", at=(9, 9, 9))]
    new = [row(1, "Shaft"), row(2, "FR4 disc", at=(0, 0, 1), volume=1100.0), row(3, "FR4 disc", at=(0, 0, 2), volume=1100.0),
           row(4, "Magnet", at=(5, 0, 0)), row(5, "Coil", at=(0, 5, 0)), row(6, "Coil", at=(0, 6, 0))]
    r = C.compare(old, new)
    assert [x["id"] for x in r["unchanged"]] == ["Part_1", "Part_4"]
    assert [x["id"] for x in r["changed"]] == ["Part_2", "Part_3"]
    assert [x["id"] for x in r["added"]] == ["Part_5", "Part_6"] and [x["label"] for x in r["removed"]] == ["Old bracket"]
    doc = C.changes_document(old, new, "v52", "v53")
    assert doc["changed_names"] == [{"name": "FR4 disc", "count": 2}] and doc["added_names"] == [{"name": "Coil", "count": 2}]
    assert doc["counts"] == {"changed": 2, "added": 2, "removed": 1, "unchanged": 2} and doc["removed"][0]["label"] == "Old bracket"


def test_a_renamed_or_moved_solid_with_the_same_geometry_is_not_a_change_and_a_re_export_is_stable():
    old = [row(1, "Bolt", path=("A",)), row(2, "Plate", volume=1234.5678)]
    new = [row(1, "Bolt M5", path=("B",)), row(2, "Plate", volume=1234.5679)]          # renamed + moved; a volume jitter in the 7th digit
    r = C.compare(old, new)
    assert not r["changed"] and not r["added"] and not r["removed"]


def test_a_centre_just_below_zero_is_the_same_place():
    r = C.compare([row(1, "Core", at=(0, 0, 0))], [row(1, "Stator", at=(-0.001, 0, -0.0004))])
    assert len(r["unchanged"]) == 1 and not r["added"] and not r["removed"]


def test_repeated_names_pair_by_the_nearest_centroid():
    old = [row(1, "Screw", at=(0, 0, 0)), row(2, "Screw", at=(100, 0, 0))]
    new = [row(1, "Screw", at=(0, 0, 0)), row(2, "Screw", at=(100, 0, 0), volume=999.0)]
    r = C.compare(old, new)
    assert [x["id"] for x in r["changed"]] == ["Part_2"] and [x["id"] for x in r["unchanged"]] == ["Part_1"]


cq = pytest.importorskip("cadquery")


def _step(path: Path, boxes):
    """A STEP with named boxes: ``boxes`` = [(name, (x, y, z), (dx, dy, dz))]."""
    asm = cq.Assembly(name="Asm")
    for name, at, size in boxes:
        asm.add(cq.Workplane("XY").box(*size), name=name, loc=cq.Location(cq.Vector(*at)), color=cq.Color(0.2, 0.4, 0.8))
    asm.save(str(path), "STEP")
    return path


def test_solid_rows_follow_the_glb_node_order_and_carry_the_labels(tmp_path):
    p = _step(tmp_path / "a.step", [("Base", (0, 0, 0), (20, 20, 5)), ("Disc", (0, 0, 10), (8, 8, 2))])
    rows = C.solid_rows(str(p), coloured=True)
    assert [r["id"] for r in rows] == ["Part_1", "Part_2"] and {r["label"] for r in rows} == {"Base", "Disc"}
    assert all(r["volume"] > 0 and len(r["bbox"]) == 6 for r in rows)


@pytest.fixture()
def cad_root(tmp_path, monkeypatch):
    root = tmp_path / "shared" / "cad"
    (root / "DIE X" / "L1").mkdir(parents=True)
    monkeypatch.setenv("MOTRES_CAD_ROOT", str(root))
    monkeypatch.delenv("MOTRES_GLTFPACK", raising=False)
    return root


def test_install_twice_moves_the_set_to_previous_writes_the_changes_and_backs_up(tmp_path, cad_root):
    from motor_ai_sim.production import install_model as I
    v52 = _step(tmp_path / "v52.step", [("Base", (0, 0, 0), (20, 20, 5)), ("Disc", (0, 0, 10), (8, 8, 2)), ("Bolt", (9, 9, 0), (2, 2, 6))])
    v53 = _step(tmp_path / "v53.step", [("Base", (0, 0, 0), (20, 20, 5)), ("Disc", (0, 0, 10), (8, 8, 3)), ("Coil", (-9, 9, 0), (3, 3, 4))])
    cfg = cad_root / "DIE X" / "L1"
    plan = I.install("DIE X", "L1", str(v52), version="Fusion X v52", source_file="v52.step", motor_id="m1", dry_run=True, root=cad_root)
    assert plan["dry_run"] is True and not (cfg / "manifest.json").exists()                  # a dry run writes nothing
    first = I.install("DIE X", "L1", str(v52), version="Fusion X v52", source_file="v52.step", motor_id="m1", root=cad_root)
    assert first["compare"] is None and (cfg / "m1_solids.json").is_file() and not (cfg / "m1_changes.json").exists()
    m1 = json.loads((cfg / "manifest.json").read_text())
    assert m1["schema"] == "motres-cad-manifest/1" and m1["kind"] == "imported" and m1["source"]["file"] == "v52.step" and m1["conversion"]["solids"] == 3
    assert m1["files"]["m1_full.glb"]["bytes"] > 0 and "compare" not in m1
    second = I.install("DIE X", "L1", str(v53), version="Fusion X v53", source_file="v53.step", motor_id="m1", root=cad_root)
    assert second["compare"]["changed_n"] == 1 and second["compare"]["added_n"] == 1 and second["compare"]["removed_n"] == 1
    ch = json.loads((cfg / "m1_changes.json").read_text())
    assert ch["from"] == "Fusion X v52" and ch["to"] == "Fusion X v53" and ch["changed_names"] == [{"name": "Disc", "count": 1}] and ch["added_names"] == [{"name": "Coil", "count": 1}]
    assert [r["label"] for r in ch["removed"]] == ["Bolt"]
    prev = cfg / "previous"
    assert (prev / "m1_full.glb").is_file() and (prev / "m1_solids.json").is_file() and json.loads((prev / "manifest.json").read_text())["source"]["file"] == "v52.step"
    assert json.loads((cfg / "manifest.json").read_text())["compare"]["file"] == "m1_changes.json"
    backups = sorted(p.name for p in cad_root.parent.iterdir() if p.name.startswith("cad_backup_"))
    assert len(backups) == 2 and not list(cfg.glob(".stage-*"))                              # a dated copy of each replaced set, no staging left behind


def test_the_previous_step_builds_the_solids_list_once(tmp_path, cad_root):
    from motor_ai_sim.production import install_model as I
    v52 = _step(tmp_path / "v52.step", [("Base", (0, 0, 0), (20, 20, 5)), ("Disc", (0, 0, 10), (8, 8, 2))])
    v53 = _step(tmp_path / "v53.step", [("Base", (0, 0, 0), (20, 20, 5)), ("Disc", (0, 0, 10), (8, 8, 3))])
    cfg = cad_root / "DIE X" / "L1"
    (cfg / "manifest.json").write_text(json.dumps({"motor_id": "m1", "files": {"m1_full.glb": {}}}))     # an older set with no solids list
    (cfg / "m1_full.glb").write_bytes(b"old")
    out = I.install("DIE X", "L1", str(v53), version="Fusion X v53", source_file="v53.step", previous_step=str(v52), root=cad_root)
    assert out["compare"]["changed_n"] == 1 and out["compare"]["added_n"] == 0
    assert (cfg / "previous" / "m1_solids.json").is_file()


def test_the_change_list_route_and_the_model_list(tmp_path, cad_root, monkeypatch):
    from motor_ai_sim import model3d as M
    cfg = cad_root / "DIE X" / "L1"
    (cfg / "m1_full.glb").write_bytes(b"glb")
    (cfg / "m1_changes.json").write_text(json.dumps({"changed": ["Part_2"]}))
    (cfg / "manifest.json").write_text(json.dumps({"motor_id": "m1", "files": {"m1_full.glb": {"sha256": "x"}, "m1_changes.json": {"sha256": "y"}},
                                                    "compare": {"from": "v52", "to": "v53", "changed_n": 1, "added_n": 0, "removed_n": 0}}))
    e = M.find("DIE X", "L1", cad_root)
    assert M.file_row(e, "changes")["name"] == "m1_changes.json"
    assert M.model_info(e)["compare"] == {"from": "v52", "to": "v53", "changed_n": 1, "added_n": 0, "removed_n": 0}
    (cfg / "m1_changes.json").unlink()
    assert "compare" not in M.model_info(M.find("DIE X", "L1", cad_root))                     # no file, no toggle


def test_the_manifest_keeps_the_document_row_note_and_template_name_and_takes_the_hash_of_the_source(tmp_path, cad_root):
    from motor_ai_sim.production import install_model as I
    cfg = cad_root / "DIE X" / "L1"
    (cfg / "manifest.json").write_text(json.dumps({"motor_id": "m1", "param_hash": "OLDHASH", "template": {"name": "fusion-import", "version": "v52"},
                                                    "source": {"system": "Fusion", "document": "CILN28 200 L65", "version": "v52", "row": "G2-L65-17t", "note": "kept note"}}))
    v53 = _step(tmp_path / "v53.step", [("Base", (0, 0, 0), (20, 20, 5))])
    out = I.install("DIE X", "L1", str(v53), version="Fusion CILN28 200 L65 v53", source_file="v53.step", root=cad_root)
    m = json.loads((cfg / "manifest.json").read_text())
    assert m["source"]["document"] == "CILN28 200 L65" and m["source"]["version"] == "v53" and m["source"]["row"] == "G2-L65-17t" and m["source"]["note"] == "kept note"
    assert m["template"]["name"] == "fusion-import" and m["template"]["version"] == "Fusion CILN28 200 L65 v53"
    assert m["param_hash"] == out["source"]["sha256"] != "OLDHASH"                           # the new model is never named by the old hash
    I.install("DIE X", "L1", str(v53), version="Fusion CILN28 200 L65 v54", source_file="v54.step", document="Other doc", row="R2", note="n2", root=cad_root)
    m = json.loads((cfg / "manifest.json").read_text())
    assert (m["source"]["document"], m["source"]["row"], m["source"]["note"], m["source"]["version"]) == ("Other doc", "R2", "n2", "v54")


def test_the_backup_does_not_copy_previous_again_and_the_cli_takes_a_root(tmp_path, cad_root, capsys):
    from motor_ai_sim.production import install_model as I
    v = _step(tmp_path / "v.step", [("Base", (0, 0, 0), (20, 20, 5))])
    I.main(["DIE X", "L1", str(v), "--version", "A B v1", "--source-file", "v.step", "--motor-id", "m1", "--root", str(cad_root)])
    I.main(["DIE X", "L1", str(v), "--version", "A B v2", "--source-file", "v.step", "--root", str(cad_root)])
    third = I.install("DIE X", "L1", str(v), version="A B v3", source_file="v.step", root=cad_root)
    assert (cad_root / "DIE X" / "L1" / "previous").is_dir()
    assert not (Path(third["backup"]) / "previous").exists()


def test_the_compare_from_label_and_the_backup_name_use_the_version_being_replaced(tmp_path, cad_root):
    from motor_ai_sim.production import install_model as I
    cfg = cad_root / "DIE X" / "L1"
    (cfg / "manifest.json").write_text(json.dumps({"motor_id": "m1", "source": {"system": "Fusion", "document": "CILN28 200 L65", "version": "v52"}}))
    assert I.version_label(json.loads((cfg / "manifest.json").read_text())) == "Fusion CILN28 200 L65 v52"
    assert I.version_label({"template": {"version": "1.2"}}) == "1.2" and I.version_label({}) == "previous"
    v52 = _step(tmp_path / "a.step", [("Base", (0, 0, 0), (20, 20, 5)), ("Disc", (0, 0, 10), (8, 8, 2))])
    v53 = _step(tmp_path / "b.step", [("Base", (0, 0, 0), (20, 20, 5)), ("Disc", (0, 0, 10), (8, 8, 3))])
    out = I.install("DIE X", "L1", str(v53), version="Fusion CILN28 200 L65 v53", source_file="b.step", previous_step=str(v52), root=cad_root)
    assert out["compare"]["from"] == "Fusion CILN28 200 L65 v52" and out["compare"]["to"] == "Fusion CILN28 200 L65 v53"
    assert "Fusion-CILN28-200-L65-v52" in out["backup"] and "v53" not in out["backup"]


def test_an_unwritable_folder_gives_a_message_naming_it(tmp_path, cad_root, monkeypatch):
    from motor_ai_sim.production import install_model as I
    v = _step(tmp_path / "v.step", [("Base", (0, 0, 0), (20, 20, 5))])
    def deny(self, *a, **k):
        raise PermissionError(13, "denied")
    monkeypatch.setattr(Path, "mkdir", deny)
    with pytest.raises(SystemExit, match="L1"):
        I.install("DIE X", "L1", str(v), version="A B v1", source_file="v.step", motor_id="m1", root=cad_root)
