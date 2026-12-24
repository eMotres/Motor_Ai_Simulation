"""Two saves of one motor at the same time lose nothing (results review, 2026-12-24).

Every catalogue save is "load the document, change a part, write the document".  Three ways a change was lost:

* two overlapping saves each wrote the document they had read: the later one dropped the duty the earlier one had added;
* both wrote through the same ``<name>.tmp``: the second one truncated the first one's half-written file and published it;
* two saves within one second gave their history snapshots one name: the version from before the first save was overwritten.
"""
from __future__ import annotations

import threading
import time

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim.routes import family as fam

DIE, CFG = "TEST 200 die", "L150"


@pytest.fixture
def motor(tmp_path, monkeypatch):
    root = tmp_path / "dies"
    (root / DIE).mkdir(parents=True)
    (root / DIE / "die.yaml").write_text(yaml.safe_dump({"name": DIE, "locked": False, "geometry": {
        "stator_diameter": 200.0, "num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 7,
        "motor_length": 150}}, sort_keys=False), encoding="utf-8")
    (root / DIE / f"{CFG}.yaml").write_text(yaml.safe_dump({
        "name": CFG, "die": DIE, "role": "motor", "geometry_overrides": {"motor_length": 150},
        "winding": {"connection": "4S", "star_delta": "star"}, "duties": [
            {"name": "rated", "mode": "motor", "current_arms": 10.0, "rpm": 120.0, "gamma_deg": 0.0, "note": ""}]},
        sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(fam, "_DIES_DIR", root)
    monkeypatch.setattr(fam, "_CTX_FILE", tmp_path / ".family_context.json")
    monkeypatch.setattr(fam, "_acting_account", lambda *_a, **_k: ("A", "a@example.com"))
    monkeypatch.setattr(fam, "may_see_die", lambda *_a, **_k: True)
    monkeypatch.setattr(fam, "_live_cfg", lambda: {})
    return root


def _duty(name, note=""):
    return fam.DutyCreate(die=DIE, config=CFG, duty=fam.DutySpec(
        name=name, mode="motor", current_arms=20.0, rpm=300.0, gamma_deg=0.0, note=note))


def _doc(root):
    return yaml.safe_load((root / DIE / f"{CFG}.yaml").read_text(encoding="utf-8"))


def test_two_overlapping_saves_of_one_motor_both_stay(motor, monkeypatch):
    real = fam._load_yaml

    def slow(p, what):
        d = real(p, what)
        if what == "configuration":
            time.sleep(0.25)                      # the window in which the other save reads the same old document
        return d

    monkeypatch.setattr(fam, "_load_yaml", slow)
    errors = []

    def go(fn):
        try:
            fn()
        except Exception as exc:                  # noqa: BLE001 - reported below
            errors.append(exc)

    jobs = [threading.Thread(target=go, args=(fn,)) for fn in (
        lambda: fam.upsert_duty(_duty("cruise"), _w={}),
        lambda: fam.upsert_duty(_duty("peak"), _w={}),
        lambda: fam.record_duty_result(fam.DutyResult(die=DIE, config=CFG, duty="rated",
                                                      result={"efficiency_pct": 95.0}), _w={}))]
    for t in jobs:
        t.start()
    for t in jobs:
        t.join(20)
    assert not errors
    by = {d["name"]: d for d in _doc(motor)["duties"]}
    assert set(by) == {"rated", "cruise", "peak"}
    assert by["rated"]["result"]["efficiency_pct"] == 95.0


def test_a_save_that_cannot_start_is_refused_and_writes_nothing(motor, monkeypatch):
    before = (motor / DIE / f"{CFG}.yaml").read_bytes()
    monkeypatch.setattr(fam, "_SAVE_WAIT_S", 0.05)
    held, done = threading.Event(), threading.Event()

    def holder():
        with fam.catalog_save():
            held.set()
            done.wait(10)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(5)
    try:
        with pytest.raises(HTTPException) as e:
            fam.upsert_duty(_duty("cruise"), _w={})
        assert e.value.status_code == 503
    finally:
        done.set()
        t.join(5)
    assert (motor / DIE / f"{CFG}.yaml").read_bytes() == before
    fam.upsert_duty(_duty("cruise"), _w={})       # and the next one goes through
    assert [d["name"] for d in _doc(motor)["duties"]] == ["rated", "cruise"]


def test_a_second_writer_does_not_publish_the_first_ones_half_written_file(motor, monkeypatch):
    p = motor / DIE / f"{CFG}.yaml"
    real, half, go_on, errors = yaml.safe_dump, threading.Event(), threading.Event(), []

    def dump(d, stream=None, **kw):
        if stream is not None and d.get("name") == "first":
            text = real(d, **kw)
            stream.write(text[:20])
            stream.flush()
            half.set()
            go_on.wait(10)
            stream.write(text[20:])
            return None
        return real(d, stream, **kw)

    monkeypatch.setattr(fam.yaml, "safe_dump", dump)

    def first():
        try:
            fam._save_yaml(p, {"name": "first", "note": "x" * 200})
        except Exception as exc:                  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=first)
    t.start()
    assert half.wait(5)
    fam._save_yaml(p, {"name": "second"})
    assert yaml.safe_load(p.read_text(encoding="utf-8")) == {"name": "second"}
    go_on.set()
    t.join(10)
    assert not errors
    assert yaml.safe_load(p.read_text(encoding="utf-8")) == {"name": "first", "note": "x" * 200}
    assert not list(p.parent.glob("*.tmp"))


def test_every_version_of_a_quick_series_of_saves_is_in_the_history(motor):
    p = motor / DIE / f"{CFG}.yaml"
    original = p.read_text(encoding="utf-8")
    for i in range(3):                            # what one press of Save does: point, result, waveforms
        fam._save_yaml(p, {"name": CFG, "step": i})
    snaps = sorted((motor / ".history" / DIE).glob(f"{CFG}.*.yaml"))
    texts = [s.read_text(encoding="utf-8") for s in snaps]
    assert texts[0] == original                   # the version from before the first save is still there
    assert [yaml.safe_load(t).get("step") for t in texts] == [None, 0, 1]
    assert len({fam._hist_parse_stamp(s.name, CFG) for s in snaps}) == 3      # each one can be named by a restore
    for i in range(40):
        fam._save_yaml(p, {"name": CFG, "step": 100 + i})
    assert len(list((motor / ".history" / DIE).glob(f"{CFG}.*.yaml"))) == 30
