"""The part keeps the STEP's own file name when it is given (owner 2026-12-02: drawing and STEP carry the same name); nothing else about ``optional_step`` changes."""
from motor_ai_sim.production import models


def test_optional_step_keeps_a_given_name_and_is_unchanged_without_one():
    assert models.normalize_part({"optional_step": {"file_id": "f1"}})["optional_step"] == {"file_id": "f1"}
    assert models.normalize_part({"optional_step": {"file_id": "f1", "name": " shaft_40.step "}})["optional_step"] == {"file_id": "f1", "name": "shaft_40.step"}
    assert models.normalize_part({"optional_step": {"name": "x.step"}})["optional_step"] is None
