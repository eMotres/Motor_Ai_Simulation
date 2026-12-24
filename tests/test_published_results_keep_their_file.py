"""Results published earlier are not replaced when their file cannot be read."""
import json

from motor_ai_sim import duty_results as DR
from motor_ai_sim.routes import family as fam


def test_published_results_that_cannot_be_read_stay(tmp_path, monkeypatch):
    row = {"em": {"summary": {"torque": 1.0}}}
    monkeypatch.setattr(DR, "read_all", lambda *a, **k: {"results": {"D1": {"L10": {"rated": row}}}})
    p = tmp_path / ".duty_results.json"
    broken = '{"results": {"D1": {"L20": {"rated": '
    p.write_text(broken, encoding="utf-8")
    assert fam._pub_results_store(tmp_path, "D1", None, None) == 0
    assert p.read_text(encoding="utf-8") == broken
    p.write_text(json.dumps({"results": {"D1": {"L20": {"rated": row}}}}), encoding="utf-8")
    assert fam._pub_results_store(tmp_path, "D1", None, None) == 2
    assert set(json.loads(p.read_text(encoding="utf-8"))["results"]["D1"]) == {"L10", "L20"}
