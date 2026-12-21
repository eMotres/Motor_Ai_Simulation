"""Production pages read the catalog as saved, the same for every member (coordinator 2026-12-17): a built-conductor marker written into one
account's WORKSPACE copy showed "...R..." to that account and "...F..." to the admin and the factory.  ``workspace.shared_first`` makes the
production readers (list designation, motor sheet, motor view, test sheet) read the shared layer first and never a take copy; the list
designation is cached per file and mtime; the built-conductor PATCH says which layer it wrote.  Synthetic data only."""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest
import yaml

from motor_ai_sim import built_conductor as BC
from motor_ai_sim import motor_designation as MD
from motor_ai_sim import workspace as W
from motor_ai_sim.production import routes as R

DIE, CFG = "CIANO14 80 test", "L12"
AGENT = "agent@example.com"
GEO = {"num_slots": 12, "num_poles": 14, "stator_diameter": 80, "motor_length": 12, "wire_width": 0.4, "wire_height": 0.49,
       "num_wires_per_slot": 60, "air_gap": 0.5}
D_OK = round(math.sqrt(4 * 0.4 * 0.49 / math.pi), 2)


def _write(root: Path, marker: bool):
    d = root / DIE
    d.mkdir(parents=True)
    (d / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "geometry": dict(GEO)}), encoding="utf-8")
    cfg = {"name": CFG, "die": DIE, "winding": {"connection": "4S", "star_delta": "star", "n_parallel": 1}, "materials": {"slot": "copper"}}
    if marker:
        cfg[BC.KEY] = {"shape": "round", "diameter_mm": D_OK}
    (d / f"{CFG}.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")


@pytest.fixture()
def layered(tmp_path, monkeypatch):
    from motor_ai_sim.routes import family as fam
    tree = tmp_path / "srv"
    shared, published, works = tree / "shared", tree / "published", tree / "workspaces"
    for d in (shared / "dies", published, works):
        d.mkdir(parents=True)
    shutil.copy2(Path(__file__).resolve().parents[1] / "config" / "motor_config.yaml", shared / "motor_config.yaml")
    monkeypatch.setenv("WORKSPACES_ROOT", str(works))
    monkeypatch.setenv("SHARED_ROOT", str(shared))
    monkeypatch.setenv("PUBLISHED_ROOT", str(published))
    monkeypatch.delitem(fam.__dict__, "_DIES_DIR", raising=False)
    _write(shared / "dies", marker=False)                                   # the catalog as saved: modelled flat wire, no marker
    _write(works / W.workspace_id(AGENT) / "dies", marker=True)             # one account's private copy carries the marker
    R._DESIGNATION_CACHE.clear()
    with W.use_workspace(W.workspace_for_identity(AGENT)):
        yield {"shared": shared, "ws": works / W.workspace_id(AGENT)}
    R._DESIGNATION_CACHE.clear()


def test_the_account_alone_sees_its_copy_production_reads_the_catalog(layered):
    assert W.resolve_die_dir(DIE) == layered["ws"] / "dies" / DIE                       # an ordinary read: his copy first
    assert MD.display_designation(MD.for_motor(DIE, CFG)).endswith("R4SY")
    with W.shared_first():
        assert W.resolve_die_dir(DIE) == layered["shared"] / "dies" / DIE
        assert MD.display_designation(MD.for_motor(DIE, CFG)).endswith("F4SY")
    assert W.resolve_die_dir(DIE) == layered["ws"] / "dies" / DIE                       # reset after the block
    assert R._list_designation({"die": DIE, "config": CFG}).endswith("F4SY")          # the list shows what the factory sees


def test_list_designation_is_cached_until_a_file_changes(layered, monkeypatch):
    calls = []
    real = MD.for_motor
    monkeypatch.setattr(MD, "for_motor", lambda d, c: calls.append((d, c)) or real(d, c))
    first = R._list_designation({"die": DIE, "config": CFG})
    assert R._list_designation({"die": DIE, "config": CFG}) == first and len(calls) == 1
    f = layered["shared"] / "dies" / DIE / f"{CFG}.yaml"
    doc = yaml.safe_load(f.read_text(encoding="utf-8"))
    doc[BC.KEY] = {"shape": "round", "diameter_mm": D_OK}                               # the shared catalog gets the marker
    f.write_text(yaml.safe_dump(doc), encoding="utf-8")
    st = f.stat()
    import os
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert R._list_designation({"die": DIE, "config": CFG}).endswith("R4SY") and len(calls) == 2


def test_a_missing_configuration_gives_no_designation(layered):
    assert R._list_designation({"die": DIE, "config": "L99"}) == ""
    assert R._list_designation({"die": "NO SUCH 1", "config": CFG}) == ""


def test_built_conductor_patch_says_which_layer_it_wrote(layered, monkeypatch):
    from motor_ai_sim.routes import family
    monkeypatch.setattr(family, "_require_die_write", lambda *a, **k: None)
    eng = {"user": {"email": AGENT, "role": "engineer"}, "is_admin": False}
    out = family.patch_config_built_conductor(DIE, CFG, family.BuiltConductorPatch(shape=None, reason="test"), eng)
    assert out["layer"] == "workspace" and out["factory_visible"] is False and "shared catalog" in out["warning"]
