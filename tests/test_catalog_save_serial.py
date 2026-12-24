"""Two saves of one motor at the same time lose nothing (results review, 2026-12-24).

Every catalogue save is "load the document, change a part, write the document".  Three ways a change was lost:

* two overlapping saves each wrote the document they had read: the later one dropped the duty the earlier one had added;
* both wrote through the same ``<name>.tmp``: the second one truncated the first one's half-written file and published it;
* two saves within one second gave their history snapshots one name: the version from before the first save was overwritten.

And the lock itself (``catalog_lock``): it is never passed over while another process holds it, and a job that carries a computed
result is not sent away like a click.
"""
from __future__ import annotations

import io
import logging
import threading
import time

import pytest
import yaml
from fastapi import HTTPException

from motor_ai_sim import catalog_lock as CL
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
    monkeypatch.setenv("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "registry"))
    return root


class _Busy:
    """Somebody else's save: another thread that holds the catalogue until ``free()``."""

    def __init__(self, lock=None):
        self._lock, self._held, self._done = lock or CL.LOCK, threading.Event(), threading.Event()
        self._t = threading.Thread(target=self._run)
        self._t.start()
        assert self._held.wait(5)

    def _run(self):
        assert self._lock.acquire()
        self._held.set()
        self._done.wait(20)
        self._lock.release()

    def free(self):
        self._done.set()
        self._t.join(10)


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
    monkeypatch.setattr(CL, "CLICK_WAIT_S", 0.05)
    other = _Busy()
    try:
        with pytest.raises(HTTPException) as e:
            fam.upsert_duty(_duty("cruise"), _w={})
        assert e.value.status_code == 503
        assert int(e.value.headers["Retry-After"]) > 0
    finally:
        other.free()
    assert (motor / DIE / f"{CFG}.yaml").read_bytes() == before
    fam.upsert_duty(_duty("cruise"), _w={})       # and the next one goes through
    assert [d["name"] for d in _doc(motor)["duties"]] == ["rated", "cruise"]


def test_the_result_of_a_job_waits_for_the_save_before_it_and_is_filed(motor, monkeypatch, caplog):
    """A queued test point: the solve took minutes, the catalogue is busy for longer than a click would wait."""
    from motor_ai_sim import jobs
    from motor_ai_sim.motor_tests import compute as C
    monkeypatch.setattr(CL, "CLICK_WAIT_S", 0.05)
    monkeypatch.setattr(CL, "JOB_SAY_S", 0.1)
    other = _Busy()
    threading.Timer(0.6, other.free).start()
    point = {"name": "test 300 rpm 20 A", "mode": "motor", "current_arms": 20.0, "rpm": 300.0, "gamma_deg": 0.0}
    rec = jobs.make_record("motor_tests", body={})
    with caplog.at_level(logging.WARNING, logger=CL.log.name), jobs._job_context(rec):
        C._save(DIE, CFG, point, {"summary": {"rpm": 300.0, "T_em_avg_Nm": 12.5}}, None, {})
    got = next(d for d in _doc(motor)["duties"] if d["name"] == point["name"])
    assert got["summary"]["T_em_avg_Nm"] == 12.5
    assert "waits since" in caplog.text           # and the operator can see what it waited for


@pytest.mark.skipif(CL._fl._fcntl is None, reason="the lock between processes needs fcntl")
def test_a_save_never_goes_on_beside_the_save_of_another_process(motor, monkeypatch):
    monkeypatch.setenv("MOTRES_MULTI_PROCESS", "1")
    monkeypatch.setenv("MOTRES_LOCK_TIMEOUT_S", "0.1")                 # after this a session store goes on without the lock
    monkeypatch.setattr(CL, "CLICK_WAIT_S", 0.5)
    before = (motor / DIE / f"{CFG}.yaml").read_bytes()
    other = _Busy(CL._fl.StoreLock(CL.store_path, isolated=True))      # "the other process": a lock object of its own on the same file
    try:
        with pytest.raises(HTTPException) as e:
            fam.upsert_duty(_duty("cruise"), _w={})
        assert e.value.status_code == 503
        assert (motor / DIE / f"{CFG}.yaml").read_bytes() == before
    finally:
        other.free()
    fam.upsert_duty(_duty("cruise"), _w={})
    assert [d["name"] for d in _doc(motor)["duties"]] == ["rated", "cruise"]


@pytest.mark.skipif(CL._fl._fcntl is None, reason="the lock between processes needs fcntl")
def test_a_lock_file_that_cannot_be_opened_does_not_close_the_catalogue(motor, monkeypatch, tmp_path):
    monkeypatch.setenv("MOTRES_MULTI_PROCESS", "1")
    (tmp_path / "a file").write_text("x")
    monkeypatch.setenv("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "a file"))    # no folder can be made there
    fam.upsert_duty(_duty("cruise"), _w={})
    assert [d["name"] for d in _doc(motor)["duties"]] == ["rated", "cruise"]


def test_a_save_that_held_the_catalogue_long_is_named_in_the_log(motor, monkeypatch, caplog):
    monkeypatch.setattr(CL, "SLOW_HOLD_S", 0.0)
    with caplog.at_level(logging.WARNING, logger=CL.log.name):
        fam.upsert_duty(_duty("cruise"), _w={})
    assert "upsert_duty held the catalogue for" in caplog.text


def test_a_new_revision_takes_the_catalogue_before_the_archive_and_the_revision_records(monkeypatch):
    """A rename holds the catalogue when it asks for the archive's lock; the other order would make the two wait for each other."""
    from motor_ai_sim import config_archive as CA, motor_revisions as MR
    seen = []

    class _L:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            seen.append(self.name)

        def __exit__(self, *_a):
            return None

    monkeypatch.setattr(fam, "catalog_save", lambda *_a: _L("catalogue"))
    monkeypatch.setattr(CA, "lifecycle_lock", lambda: _L("archive"))
    monkeypatch.setattr(MR, "_lock", lambda: _L("revisions"))
    monkeypatch.setattr(MR, "get_lineage", lambda _id: None)
    with pytest.raises(HTTPException):
        MR.new_revision("x", reason="test", who={}, actor="a@example.com")
    assert seen == ["catalogue", "archive", "revisions"]


def test_the_fast_writer_writes_the_same_text(motor):
    doc = {"name": "L150", "note": "längere Notiz: 中文, a colon: and a # sign, " + "word " * 60, "multi": "one\ntwo\n", "empty": "", "none": None,
           "yes": "yes", "number as text": "1e3", "on": True, "list": [1, 2.5, -0.0, 1e-07, 12345678901234567890], "nested": [{"a": []}, {"b": {}}],
           "2026-12-24": "2026-12-24", "svg": "<svg d=\"M0 0 L1.5 2\"/>" * 40}
    a, b = io.StringIO(), io.StringIO()
    fam._dump_yaml(doc, a)
    yaml.safe_dump(doc, b, sort_keys=False, allow_unicode=True)
    assert a.getvalue() == b.getvalue()
    assert yaml.safe_load(a.getvalue()) == doc


def test_a_second_writer_does_not_publish_the_first_ones_half_written_file(motor, monkeypatch):
    p = motor / DIE / f"{CFG}.yaml"
    real, half, go_on, errors = fam._dump_yaml, threading.Event(), threading.Event(), []

    def dump(d, f):
        if d.get("name") != "first":
            return real(d, f)
        whole = io.StringIO()
        real(d, whole)
        text = whole.getvalue()
        f.write(text[:20])
        f.flush()
        half.set()
        go_on.wait(10)
        f.write(text[20:])
        return None

    monkeypatch.setattr(fam, "_dump_yaml", dump)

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
