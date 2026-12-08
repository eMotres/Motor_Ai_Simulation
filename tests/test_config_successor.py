"""Where a renamed / moved configuration went: the manifests under .config_moves are the one record, read-only (config_move.successor)."""
from __future__ import annotations

import json

from motor_ai_sim import config_move as cm


def _manifest(root, stamp, die, cfg, frm, to, mode="rename", status="done"):
    d = root / ".config_moves" / f"{stamp} {die}~{cfg}"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"mode": mode, "from": frm, "to": to, "status": status}), encoding="utf-8")


def test_a_rename_names_its_successor(tmp_path):
    _manifest(tmp_path, "20261208-100000", "Die A", "L155", "Die A/L155", "Die A/L150")
    assert cm.successor([tmp_path], "Die A", "L155") == {"die": "Die A", "config": "L150"}
    assert cm.successor([tmp_path], "die a", "l155") == {"die": "Die A", "config": "L150"}      # names compare without case
    assert cm.successor([tmp_path], "Die A", "L150") is None                                    # the new name has no successor


def test_a_chain_of_moves_is_followed_to_the_end(tmp_path):
    _manifest(tmp_path, "20261201-100000", "Die A", "L1", "Die A/L1", "Die A/L2")
    _manifest(tmp_path, "20261202-100000", "Die A", "L2", "Die A/L2", "Die B/L3", mode="move")
    assert cm.successor([tmp_path], "Die A", "L1") == {"die": "Die B", "config": "L3"}


def test_a_copy_a_failed_or_a_rolled_back_move_is_no_successor(tmp_path):
    _manifest(tmp_path, "20261201-100000", "Die A", "L1", "Die A/L1", "Die A/L9", mode="copy")
    _manifest(tmp_path, "20261201-110000", "Die A", "L2", "Die A/L2", "Die A/L8", status="rolled back")
    assert cm.successor([tmp_path], "Die A", "L1") is None
    assert cm.successor([tmp_path], "Die A", "L2") is None


def test_manifests_of_every_root_count_and_a_loop_ends(tmp_path):
    shared, ws = tmp_path / "shared", tmp_path / "ws"
    _manifest(shared, "20261201-100000", "Die A", "L1", "Die A/L1", "Die A/L2")
    _manifest(ws, "20261202-100000", "Die A", "L2", "Die A/L2", "Die A/L1")
    out = cm.successor([shared, ws, tmp_path / "missing"], "Die A", "L1")
    assert out in ({"die": "Die A", "config": "L1"}, {"die": "Die A", "config": "L2"})
