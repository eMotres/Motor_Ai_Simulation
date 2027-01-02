import json

from motor_ai_sim.machining import automatic


def _model(tmp_path, name):
    model = tmp_path / "models" / name
    model.mkdir(parents=True)
    (model / "v0001.sc").write_text("a")
    (model / "v0002.sc").write_text("b")
    return model


def test_only_listed_models_are_checked_by_themselves(tmp_path):
    out, files = tmp_path / "out", tmp_path / "files"
    out.mkdir()
    inside, outside = _model(tmp_path, "prj-a"), _model(tmp_path, "prj-b")
    assert automatic.version_dirs(outside, files, out) == [("v0002", False)]  # no list: as before
    (out / "automatic.json").write_text(json.dumps({"models": ["prj-a"]}))
    assert automatic.version_dirs(inside, files, out) == [("v0002", False)]
    assert automatic.version_dirs(outside, files, out) == []
    state = json.loads((out / "prj-b/v0002/state.json").read_text())
    assert state["state"] == "failed" and "on request" in state["error"]
    (out / "prj-b/request-v0001").write_text("requested")
    assert automatic.version_dirs(outside, files, out) == [("v0001", True)]
