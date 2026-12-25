"""The frame of a passport cooling study (scripts/passport_full.py): named for propeller air, housed for robotics as before."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def pf():
    spec = importlib.util.spec_from_file_location("passport_full_under_test", ROOT / "scripts" / "passport_full.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def wash(monkeypatch):
    from motor_ai_sim import propeller as PP
    monkeypatch.setattr(PP, "air_speed_for_thermal", lambda pid, rpm, ambient_c=15.0, **_k: {"air_speed_mps": 6.44512, "id": pid, "rpm": rpm})


def test_a_robotics_study_is_what_it_was(pf):
    was = {"ambientT": "40", "frame": "housed", "shaftExtMm": "0", "coolMode": "robotics", "boreMode": "still", "emissivity": "0.9",
           "heatPath": "housing", "endFaces": "still", "endFaceSides": "2"}
    assert pf.study_frame({"id": "r", "cooling": "robotics"}) == "housed"
    assert pf.cooling_panel("robotics", rpm=1000.0) == (was, None)
    assert pf.cooling_panel("robotics", rpm=1000.0, frame="housed")[0] == was


def test_a_housed_propeller_study_is_what_it_was(pf, wash):
    assert pf.study_frame({"id": "p", "cooling": "propeller_air", "frame": "housed"}) == "housed"
    th, op = pf.cooling_panel("propeller_air", rpm=2475.0, propeller="p1", frame="housed")
    assert th == {"ambientT": "40", "frame": "housed", "shaftExtMm": "0", "coolMode": "air", "boreMode": "none", "airSpeed": "6.4451"}
    assert op["id"] == "p1"


def test_an_open_propeller_study_has_the_wash_inside(pf, wash):
    th, _ = pf.cooling_panel("propeller_air", rpm=2475.0, propeller="p1", frame="open")
    anchor = pf.anchor_panel({}, "p1", frame="open", ambient_c=pf.COOLING_AMBIENT_C)
    assert th["frame"] == "open" and th["openAirSpeed"] == "0" and th["airSpeed"] == "6.4451"
    same = set(th) & set(anchor)
    assert {"frame", "openAirSpeed", "boreMode", "coolMode", "ambientT", "shaftExtMm"} == same
    assert {k: th[k] for k in same} == {k: anchor[k] for k in same}


def test_the_solver_reads_the_open_frame(pf, wash):
    from motor_ai_sim import thermal_settings as TS
    th, _ = pf.cooling_panel("propeller_air", rpm=2475.0, propeller="p1", frame="open")
    kw = TS.cooling_fields(th)
    assert kw["frame"] == "open" and kw["open_air_speed_mps"] == 0.0


@pytest.mark.parametrize("sd,frame", [
    ({"cooling": "propeller_air", "frame": "open"}, "open"),
    ({"cooling": "propeller_air", "panel": {"frame": "open", "openAirSpeed": "0"}}, "open"),
    ({"cooling": "propeller_air", "panel": {"frame": "housed"}}, "housed"),
    ({"cooling": "propeller_air", "frame": "open", "panel": {"frame": "open"}}, "open"),
    ({"cooling": "robotics", "panel": {"emissivity": "0.8"}}, "housed")])
def test_where_the_frame_is_named(pf, sd, frame):
    assert pf.study_frame({"id": "s", **sd}) == frame


@pytest.mark.parametrize("sd,words", [
    ({"cooling": "propeller_air"}, "needs the machine's frame"),
    ({"cooling": "propeller_air", "panel": {"emissivity": "0.8"}}, "needs the machine's frame"),
    ({"cooling": "propeller_air", "frame": "half"}, "housed | open"),
    ({"cooling": "propeller_air", "frame": "open", "panel": {"frame": "housed"}}, "the same in the study")])
def test_a_frame_that_is_not_named_or_not_clear_stops_the_study(pf, sd, words):
    with pytest.raises(SystemExit) as e:
        pf.study_frame({"id": "s1", **sd})
    assert "s1" in str(e.value) and words in str(e.value)
