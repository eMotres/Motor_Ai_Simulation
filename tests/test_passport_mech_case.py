"""Datasheet record, mechanical block: what was not in the calculation is said."""
import json

from motor_ai_sim.passport_v1.fullcard import mech_block

PULL = "limit speed without the magnetic pull of the air gap"


def _block(tmp_path, record):
    (tmp_path / "mech_M.json").write_text(json.dumps(record), encoding="utf-8")
    return mech_block(tmp_path, "M")


def test_missing_critical_speeds_and_missing_pull_are_named(tmp_path):
    out = _block(tmp_path, {"limit_speed": {"pull_load": None, "limit_speed": {"rpm_sf1": 17727}},
                            "critical_speeds_status": "no bearing in the configuration"})
    assert out["limit_speed_sf1_rpm"] == 17727
    assert out["critical"]["status"] == "no bearing in the configuration"
    assert "critical speeds not computed" in out["labels"]
    assert not any(x.startswith("beam: ") for x in out["labels"])
    assert PULL in out["labels"]


def test_a_record_with_critical_speeds_and_pull_is_unchanged(tmp_path):
    out = _block(tmp_path, {"limit_speed": {"pull_load": {"radial_force_total_n": 1.0}},
                            "critical_speeds": {"verdict": "ok"}, "critical_speeds_status": "x"})
    assert "status" not in out["critical"]
    assert out["labels"][-1].startswith("beam: ")


def test_an_older_record_without_the_new_keys_is_unchanged(tmp_path):
    out = _block(tmp_path, {"limit_speed": {"limit_speed": {"rpm_sf1": 1.0}}})
    assert "status" not in out["critical"]
    assert out["labels"][-1].startswith("beam: ") and PULL not in out["labels"]
