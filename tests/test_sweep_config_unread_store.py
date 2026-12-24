"""A sweep store that cannot be read is not replaced by the one new entry (it holds the settings of every user)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim.routes import sweep_config as SC


@pytest.mark.parametrize("text", ['{"a": {"x": 1}, "b": ', "[1]"], ids=["cut off", "a list"])
def test_an_unreadable_store_stays(tmp_path, monkeypatch, text):
    p = tmp_path / "sweep_config.json"
    monkeypatch.setitem(vars(SC), "_STORE", p)
    app = FastAPI()
    app.include_router(SC.router)
    path = next(r.path for r in SC.router.routes if r.path.endswith("/config"))
    c = TestClient(app)
    p.write_text(text, encoding="utf-8")
    r = c.put(path, json={"v": 1})
    assert r.status_code == 500, r.text
    assert p.read_text(encoding="utf-8") == text
    p.write_text('{"other": {"x": 1}}', encoding="utf-8")
    assert c.put(path, json={"v": 1}).status_code == 200
    assert '"other"' in p.read_text(encoding="utf-8")
