"""The machine of a new workspace is the made-up demonstration motor; an untouched copy of the server's file moves to it, anything else stays."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from motor_ai_sim import starter_machine as sm
from motor_ai_sim import workspace as W

DEMO = Path(__file__).resolve().parents[1] / "data" / "open" / "dies" / "Demo 80 · 24s-28p servo"
WHO = "somebody@example.test"


def _read(p) -> dict:
    return yaml.safe_load(Path(str(p)).read_text(encoding="utf-8"))


@pytest.fixture
def place(tmp_path, monkeypatch):
    """A server whose own configuration is some machine (its numbers are made up), and an empty folder of workspaces."""
    shared = tmp_path / "shared"
    shared.mkdir()
    server = _read(W.process_workspace().config_file)
    server["geometry"] = {**server["geometry"], "stator_diameter": 71.5, "motor_length": 17.25, "tooth_width": 5.55}
    server["simulation"]["rpm"] = 4321.0
    server["notes"] = "a key nobody listed"
    (shared / "motor_config.yaml").write_text(yaml.safe_dump(server, sort_keys=False), encoding="utf-8")
    monkeypatch.setenv("WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("SHARED_ROOT", str(shared))
    return server


def _again():
    """The next first request after a restart."""
    W._REG.clear()
    return W.workspace_for_identity(WHO)


def _hold(server, change=None):
    """A workspace from before: a byte copy of the server's file, then what the person changed."""
    ws = W.workspace_for_identity(WHO)
    cfg = Path(str(ws.config_file))
    cfg.write_bytes((ws.shared_root / "motor_config.yaml").read_bytes())
    if change:
        doc = _read(cfg)
        doc[change[0]][change[1]] = change[2]
        cfg.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return ws


def test_the_numbers_are_those_of_the_open_demo_die():
    die, cfg = _read(DEMO / "die.yaml"), _read(DEMO / "L25.yaml")
    machine = {**die["geometry"], **cfg["geometry_overrides"]}
    assert "demo" in die["tags"]
    assert {k: machine[k] for k in sm.GEOMETRY} == sm.GEOMETRY
    assert {k: sm.MATERIALS[k] for k in cfg["materials"]} == cfg["materials"]


def test_a_new_workspace_holds_nothing_of_the_server_machine(place):
    mine = _read(W.workspace_for_identity(WHO).config_file)
    assert mine["geometry"] == sm.document({})["geometry"] and mine["simulation"]["rpm"] == 3000.0
    assert mine["geometry_schema"] == place["geometry_schema"] and mine["mesh"] == place["mesh"]
    assert "notes" not in mine and mine["custom_materials"] == {}
    text = json.dumps({k: v for k, v in mine.items() if k not in sm.FORM_KEYS})
    assert not [v for v in ("71.5", "17.25", "5.55", "4321") if v in text]


def test_an_untouched_copy_of_the_server_file_moves(place):
    ws = _hold(place)
    assert _read(_again().config_file)["geometry"] == sm.document({})["geometry"]
    before = Path(str(ws.config_file)).read_bytes()
    _again()
    assert Path(str(ws.config_file)).read_bytes() == before


@pytest.mark.parametrize("context", [{"die": "Some die", "config": "L1"}, None])
def test_an_open_motor_is_never_replaced(place, context):
    ws = _hold(place)
    (ws.root / ".family_context.json").write_text(json.dumps(context) if context else "{half", encoding="utf-8")
    before = Path(str(ws.config_file)).read_bytes()
    _again()
    assert Path(str(ws.config_file)).read_bytes() == before


OLD = b"geometry: {stator_diameter: 63.5}\nsimulation: {rpm: 1234.0}\n"        # a made-up file from before; the server's own is another


@pytest.fixture
def old_file(place, monkeypatch):
    monkeypatch.setattr(sm, "FORMER_FILES", frozenset({hashlib.sha256(OLD).hexdigest()}))
    cfg = Path(str(W.workspace_for_identity(WHO).config_file))
    cfg.write_bytes(OLD)
    return cfg


def _kept(cfg):
    return [p.read_bytes() for p in (cfg.parent / ".config_backups").glob("motor_config_*.yaml")]


def test_an_untouched_file_from_before_moves_and_is_kept(old_file):
    _again()
    assert _read(old_file)["geometry"] == sm.document({})["geometry"] and _kept(old_file) == [OLD]
    _again()
    assert _kept(old_file) == [OLD]


def test_a_file_from_before_with_one_value_changed_stays(old_file):
    old_file.write_bytes(OLD.replace(b"1234.0", b"1235.0"))
    _again()
    assert old_file.read_bytes() == OLD.replace(b"1234.0", b"1235.0") and _kept(old_file) == []


@pytest.mark.parametrize("rows", [[{"id": "t1", "holder": WHO}], None])
def test_an_account_that_holds_a_motor_keeps_its_file(old_file, monkeypatch, rows):
    from motor_ai_sim import takes

    def active():
        if rows is None:
            raise OSError("unreadable")
        return rows
    monkeypatch.setattr(takes, "active", active)
    _again()
    assert old_file.read_bytes() == OLD and _kept(old_file) == []


def test_without_a_backup_nothing_is_replaced(old_file):
    (old_file.parent / ".config_backups").write_text("a file where the folder should be", encoding="utf-8")
    _again()
    assert old_file.read_bytes() == OLD and not list(old_file.parent.glob("*.tmp"))


def test_the_list_of_former_files_holds_checksums():
    assert sm.FORMER_FILES and all(len(h) == 64 and int(h, 16) for h in sm.FORMER_FILES)
    assert not sm.is_former(OLD)


@pytest.mark.parametrize("change", [("geometry", "tooth_width", 5.6), ("simulation", "rpm", 4322.0), ("mesh", "gap_layers", 2)])
def test_a_changed_file_stays(place, change):
    ws = _hold(place, change)
    before = Path(str(ws.config_file)).read_bytes()
    _again()
    assert Path(str(ws.config_file)).read_bytes() == before


def test_a_single_user_install_is_not_touched(tmp_path, monkeypatch):
    monkeypatch.delenv("WORKSPACES_ROOT", raising=False)
    cfg = Path(str(W.process_workspace().config_file))
    before = cfg.read_bytes()
    assert W.workspace_for_identity(WHO).is_process
    assert cfg.read_bytes() == before


def test_the_machine_is_sound_and_the_routes_serve_it(place):
    from motor_ai_sim.geometry_validation import validate_geometry
    from motor_ai_sim.routes.geometry import _resolve_geo_dict, get_geometry
    from motor_ai_sim.winding import connection_error

    token = W._WS.set(W.workspace_for_identity(WHO))
    try:
        got = get_geometry()
        assert {k: got[k] for k in sm.GEOMETRY} == pytest.approx(sm.GEOMETRY)
        assert (int(got["num_slots"]), int(got["num_poles"])) == (24, 28)
        assert connection_error(sm.WINDING["connection"], 24) is None
        report = validate_geometry(_resolve_geo_dict(None)).to_dict()
        assert report["ok"] and not report.get("violations"), report
    finally:
        W._WS.reset(token)


def test_the_file_carries_every_derived_field_the_server_file_carries():
    """A write refreshes only the derived fields a file already holds, and the solver sizes its mesh by ``slot_width``: without them a new
    account would compute on another mesh than everybody else."""
    from motor_ai_sim.geometry.motor_geometry import fresh_derived_values, stale_derived_fields
    server = yaml.safe_load((DEMO.parents[3] / "config" / "motor_config.yaml").read_text(encoding="utf-8"))
    geo = sm.document(server)["geometry"]
    derived = set(fresh_derived_values(server["geometry"])) & set(server["geometry"])
    assert "slot_width" in derived and derived <= set(geo)
    assert stale_derived_fields(geo) == {}
    assert (geo["num_slots"], geo["num_poles"], geo["stator_outer_radius"]) == (24, 28, 40)
    assert geo["slot_width"] == pytest.approx(2.8)


@pytest.mark.parametrize("opened", [True, False])
def test_work_that_comes_in_while_the_file_is_written_stays(place, monkeypatch, opened):
    """A motor opened, or a value saved, between the comparison and the replacement."""
    ws = _hold(place)
    cfg, real = Path(str(ws.config_file)), sm.document

    def slow(server):
        if opened:
            (ws.root / ".family_context.json").write_text(json.dumps({"die": "Some die"}), encoding="utf-8")
        else:
            cfg.write_text("geometry: {motor_length: 9.0}\n", encoding="utf-8")
        return real(server)
    before = cfg.read_bytes()
    monkeypatch.setattr(sm, "document", slow)
    _again()
    assert cfg.read_bytes() == (before if opened else b"geometry: {motor_length: 9.0}\n")
    assert not list(ws.root.glob("*.tmp"))


def test_a_new_file_never_replaces_one_that_came_in_meanwhile(place, monkeypatch):
    real = sm.document

    def slow(server):
        (Path(str(W.workspaces_root())) / W.workspace_id(WHO) / "motor_config.yaml").write_text("mine: 1\n", encoding="utf-8")
        return real(server)
    monkeypatch.setattr(sm, "document", slow)
    ws = W.workspace_for_identity(WHO)
    assert _read(ws.config_file) == {"mine": 1} and not list(ws.root.glob("*.tmp"))


def test_the_second_first_request_waits_for_the_machine(place, monkeypatch):
    import threading
    real, inside, go, seen = sm.document, threading.Event(), threading.Event(), []

    def slow(server):
        inside.set()
        assert go.wait(20)
        return real(server)
    monkeypatch.setattr(sm, "document", slow)

    def ask():
        seen.append(Path(str(W.workspace_for_identity(WHO).config_file)).is_file())
    one, two = threading.Thread(target=ask), threading.Thread(target=ask)
    one.start()
    assert inside.wait(20)
    two.start()
    two.join(0.3)
    assert two.is_alive() and seen == []
    go.set()
    one.join(20), two.join(20)
    assert seen == [True, True]
