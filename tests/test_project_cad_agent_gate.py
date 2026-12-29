"""Agent model creation goes through the existing account and exact-route gates."""
from __future__ import annotations

import pytest

from motor_ai_sim import auth
from .test_cad_editor import gated, _design  # noqa: F401


CREATE = "/api/cad-editor/projects/example-project/models"


def test_create_is_one_exact_agent_route():
    assert auth.agent_cad_model_route("POST", CREATE)
    assert auth.required_role("POST", CREATE) == "admin"
    for method, path in (
        ("GET", CREATE), ("PUT", CREATE), ("PATCH", CREATE), ("DELETE", CREATE),
        ("POST", CREATE + "/"), ("POST", CREATE + "/publish"),
        ("POST", "/api/cad-editor/projects/a/b/models"),
        ("POST", "/api/cad-editor/projects/../models"),
        ("POST", "/api/cad-editor/projects/%2e%2e/models"),
        ("POST", "/api/cad-editor/projects/example-project/models/prj-example"),
    ):
        assert not auth.agent_cad_model_route(method, path), (method, path)


@pytest.mark.parametrize("identity,status", [("owner", 200), ("agent", 200), ("engineer", 403), ("plain agent", 403), (None, 401)])
def test_create_uses_real_account_gate(gated, identity, status):
    client, model, identities = gated
    root = model.parent.parent / "project_models"
    before = sorted(p.name for p in root.iterdir() if p.is_dir())
    response = client.post(CREATE, headers=identities[identity] if identity else {},
                           json={"title": "Example assembly", "text": _design(), "note": "Create design", "session": "example"})
    assert response.status_code == status, response.text
    after = sorted(p.name for p in root.iterdir() if p.is_dir())
    if status == 200:
        assert response.json()["id"].startswith("prj-")
        assert len(after) == len(before) + 1
    else:
        assert after == before


def test_disabled_agent_cannot_create(gated, monkeypatch):
    client, model, identities = gated
    root = model.parent.parent / "project_models"
    before = sorted(p.name for p in root.iterdir() if p.is_dir())
    monkeypatch.setattr(auth, "solve_exempt_account", lambda _email: False)
    response = client.post(CREATE, headers=identities["agent"],
                           json={"title": "Example assembly", "text": _design(), "note": "Create design"})
    assert response.status_code == 403
    assert sorted(p.name for p in root.iterdir() if p.is_dir()) == before
