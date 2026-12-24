"""The caller's machine file (motor_config.yaml) is written as a whole, by one save at a time.

Before: three routes emptied the file and filled it again (a full disk or a reader in that moment = a machine without
geometry), and two saves that arrived together lost the first one, because each wrote the WHOLE file it had read earlier.
"""
from __future__ import annotations

import errno
import os
import threading
import time
from pathlib import Path

import pytest
import yaml

from motor_ai_sim import api
from motor_ai_sim import config as CFG


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    p = tmp_path / "motor_config.yaml"
    p.write_text(Path(str(CFG.config_path())).read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setitem(vars(api), "_CONFIG_PATH", str(p))
    return p


def _doc(p: Path) -> dict:
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def test_two_saves_at_the_same_time_both_survive(cfg, monkeypatch):
    real = api._set_part_state_in_yaml
    mesh = threading.Thread(target=lambda: api.update_mesh_config(api.MeshConfigPatch(mesh_size_mm=1.25)))

    def _meanwhile(content, part, state):
        mesh.start()                    # the mesh panel saves while this save has read the file and not written it yet
        mesh.join(0.6)
        return real(content, part, state)
    monkeypatch.setattr(api, "_set_part_state_in_yaml", _meanwhile)
    api.update_part_state(api.PartStateAssignment(part="shaft", state="reference"))
    mesh.join(20)
    doc = _doc(cfg)
    assert doc["parts"] == {"shaft": "reference"}
    assert doc["mesh"]["mesh_size_mm"] == 1.25, "the save in between was written over"


@pytest.mark.parametrize("save", [
    lambda: api.update_material(api.MaterialAssignment(part="shaft", material="copper")),
    lambda: api.update_part_state(api.PartStateAssignment(part="shaft", state="reference")),
    lambda: api._write_winding_updates({"connection": '"4S"'}),
    lambda: api.update_mesh_config(api.MeshConfigPatch(mesh_size_mm=1.25)),
], ids=["material", "part state", "winding", "mesh"])
def test_a_full_disk_never_empties_the_machine_file(cfg, monkeypatch, save):
    from motor_ai_sim import private_files
    before = cfg.read_text(encoding="utf-8")

    def _half(path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text[:200])
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(Path, "write_text", lambda self, text, *a, **k: _half(self, text))
    monkeypatch.setattr(private_files, "write_private_text", lambda path, text, encoding="utf-8": _half(path, text))
    with pytest.raises(Exception):
        save()
    monkeypatch.undo()
    assert cfg.read_text(encoding="utf-8") == before
    assert [p.name for p in cfg.parent.iterdir() if p.name.endswith(".tmp")] == []


@pytest.mark.parametrize("name", ["N45SH_150C", "steel: 0.2 mm", "a # b", "1010", "two\nlines: x", 'with "quotes"'])
def test_a_material_name_is_one_value(cfg, name):
    before = _doc(cfg)
    api.update_material(api.MaterialAssignment(part="shaft", material=name))
    after = _doc(cfg)
    assert after["materials"]["shaft"] == name
    before["materials"]["shaft"] = name
    assert after == before


def test_a_save_during_the_parse_is_seen_by_the_next_reader(tmp_path, monkeypatch):
    p = tmp_path / "motor_config.yaml"
    p.write_text("geometry: {air_gap: 1.0}\n", encoding="utf-8")
    monkeypatch.setattr(CFG, "_MTIME_PROBE_S", 0.0)
    owner, name = (CFG.OmegaConf, "load") if CFG.HAS_OMEGACONF else (yaml, "safe_load")
    real, seen = getattr(owner, name), []

    def _parse(src):
        out = real(src)
        if not seen:
            seen.append(1)              # another save lands between the read and the end of the parse
            p.write_text("geometry: {air_gap: 2.0}\n", encoding="utf-8")
            os.utime(p, (time.time() + 5, time.time() + 5))
        return out
    monkeypatch.setattr(owner, name, _parse)
    CFG.clear_config_cache(p)
    CFG.get_config(p)
    assert float(CFG.get_config(p)["geometry"]["air_gap"]) == 2.0
    CFG.clear_config_cache(p)
