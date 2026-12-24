"""A store that could not be read is shown as empty, but no save ever replaces it.

Every one of these modules loads its file, changes one entry and writes the whole file back.  Their loaders answered "empty"
for ANY failure, so a save in that moment (or after a bad hand edit) wrote a file with the one new entry and nothing else:
all other preferences, node tokens, access entries or hidden dies were gone, and the answer was "saved".
"""
from __future__ import annotations

import json

import pytest

BROKEN = '{"first": {"x": 1}, "second": {"x"'


def _panel_settings(tmp, mp):
    from motor_ai_sim.routes import panel_settings as M
    mp.setattr(M, "_store_path", lambda: str(tmp / ".panel_settings.json"))

    def save():
        with M._LOCK:
            d = M._load()
            d.setdefault("mesh", {})["shared"] = {"settings": {"a": 1}}
            M._save(d)
    return tmp / ".panel_settings.json", save


def _preferences(tmp, mp):
    from motor_ai_sim.routes import account as M
    mp.setattr(M, "_prefs_path", lambda: str(tmp / ".user_prefs.json"))
    return tmp / ".user_prefs.json", lambda: M.put_preferences({"locale": "en"}, authorization=None)


def _end3d(tmp, mp):
    from motor_ai_sim import end3d_store as M
    mp.setattr(M, "shared_path", lambda: tmp / "end_effect_passports.json")
    return tmp / "end_effect_passports.json", lambda: M.put_shared("fp", {"k": 1.0})


def _nda(tmp, mp):
    from motor_ai_sim import nda_preapproval as M
    mp.setattr(M, "path", lambda: tmp / "nda_preapproved.json")
    mp.setattr(M, "apply", lambda email: None)
    return tmp / "nda_preapproved.json", lambda: M.add("a@example.com", "2026-01-02", "paper NDA", by="admin")


def _admin_nodes(tmp, mp):
    from motor_ai_sim import cluster_monitor as M
    mp.setenv("CLUSTER_MONITOR_DIR", str(tmp))
    return tmp / "nodes.json", lambda: M.create_node("node one")


def _user_nodes(tmp, mp):
    from motor_ai_sim import compute_nodes as M
    mp.setenv("CLUSTER_MONITOR_DIR", str(tmp))
    return tmp / "user_nodes.json", lambda: M.create_node("a@example.com", "node one")


def _die_access(tmp, mp):
    from motor_ai_sim import motor_access as M
    mp.setattr(M, "_DIE_ACCESS_FILE", tmp / "die_access.json")
    return tmp / "die_access.json", lambda: M.set_die_access("D1", visibility="public")


def _hidden_dies(tmp, mp):
    from motor_ai_sim import workspace as M
    mp.setattr(M, "_tombstones_file", lambda: tmp / "shared_die_tombstones.json")
    return tmp / "shared_die_tombstones.json", lambda: M.add_tombstone("D1", by="admin")


def _region_jobs(tmp, mp):
    from motor_ai_sim.regions import compute as M
    mp.setenv("MOTRES_REGION_JOBS_FILE", str(tmp / "region_jobs_outbound.json"))
    return tmp / "region_jobs_outbound.json", lambda: M.register_outbound("t1", run_id="r", owner="o", ws_id="w", region="us")


STORES = [_panel_settings, _preferences, _end3d, _nda, _admin_nodes, _user_nodes, _die_access, _hidden_dies, _region_jobs]


@pytest.mark.parametrize("store", STORES, ids=[f.__name__.strip("_") for f in STORES])
def test_a_save_never_replaces_a_file_that_was_not_read(tmp_path, monkeypatch, store):
    path, save = store(tmp_path, monkeypatch)
    path.write_text(BROKEN, encoding="utf-8")
    with pytest.raises(OSError, match="nothing was changed"):
        save()
    assert path.read_text(encoding="utf-8") == BROKEN
    # repaired by hand: the old entries are still there and the next save adds to them
    path.write_text('{"first": {"x": 1}}', encoding="utf-8")
    save()
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["first"] == {"x": 1} and len(doc) == 2


@pytest.mark.parametrize("store", STORES, ids=[f.__name__.strip("_") for f in STORES])
def test_a_first_save_makes_the_file(tmp_path, monkeypatch, store):
    path, save = store(tmp_path, monkeypatch)
    save()
    assert len(json.loads(path.read_text(encoding="utf-8"))) == 1
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_a_removed_die_stays_hidden_while_the_list_cannot_be_read(tmp_path, monkeypatch):
    from motor_ai_sim import workspace as W
    path = tmp_path / "shared_die_tombstones.json"
    monkeypatch.setattr(W, "_tombstones_file", lambda: path)
    W.add_tombstone("D1", by="admin")
    assert W.is_tombstoned("D1")
    good = path.read_text(encoding="utf-8")
    path.write_text(BROKEN, encoding="utf-8")
    assert W.is_tombstoned("D1"), "the last list that was read still applies"
    path.write_text(good, encoding="utf-8")
    assert W.remove_tombstone("D1") and not W.is_tombstoned("D1")
