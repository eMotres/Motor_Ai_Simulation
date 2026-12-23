"""The package link of a sent order opens WITHOUT a login on a server whose door is closed (PUBLIC_EXHIBIT=0, owner 2026-12-05: the first version answered 401 there because the
test app runs with the door open).  A live token = 200, an unknown one = 404, any other method or path under the prefix stays behind the door."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.api import app
from motor_ai_sim.production import order_send as OS, store

DIE, CONFIG = "Door die", "L1"


@pytest.fixture()
def door(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "prod"))
    monkeypatch.setenv("PUBLIC_EXHIBIT", "0")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-order-link-door")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.com"})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    zip_path = tmp_path / "p.zip"
    zip_path.write_bytes(b"PK-package")
    made = OS.create_link(DIE, CONFIG, "ord_1", zip_path, "abc", "sender@example.com", "O-1_package.zip")
    return TestClient(app), made["token"]


def test_a_live_link_downloads_without_credentials_and_an_unknown_one_is_404(door):
    c, token = door
    ok = c.get(f"/api/order-links/{token}")
    assert ok.status_code == 200 and ok.content == b"PK-package"
    assert c.get("/api/order-links/" + "x" * 43).status_code == 404            # not 401: the door lets the read through, the route says it is not a link


def test_the_download_is_logged_with_the_address_of_the_client_behind_the_proxy(door, monkeypatch):
    import json
    from motor_ai_sim import client_ip
    c, token = door
    seen = []
    monkeypatch.setattr(client_ip, "resolve", lambda peer, headers: seen.append(dict(headers)) or "203.0.113.7")
    assert c.get(f"/api/order-links/{token}", headers={"X-Real-IP": "203.0.113.7"}).status_code == 200
    meta = next(store.path_for(DIE, CONFIG).glob("order_links/*.json"))
    assert json.loads(meta.read_text())["downloads"][-1]["ip"] == "203.0.113.7"
    assert {"x-real-ip": "203.0.113.7"} in seen


def test_only_a_read_of_exactly_that_path_passes_the_closed_door(door):
    c, token = door
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert c.request(method, f"/api/order-links/{token}").status_code == 401, method
    assert c.get("/api/order-links/").status_code == 401                         # the prefix itself
    assert c.get(f"/api/order-links/{token}/extra").status_code == 401
    assert c.get("/api/order-links/short").status_code == 401                    # not a token shape
    assert c.get("/api/production/anything").status_code == 401                  # the rest of the app stays closed


def test_an_expired_link_is_404_through_the_door(door):
    import json
    c, token = door
    meta = next(store.path_for(DIE, CONFIG).glob("order_links/*.json"))
    m = json.loads(meta.read_text())
    m["expires"] = time.time() - 5
    meta.write_text(json.dumps(m))
    assert c.get(f"/api/order-links/{token}").status_code == 404


def test_the_allow_list_function_knows_the_method():
    tok = "a" * 43
    assert auth.anonymous_allowed(f"/api/order-links/{tok}") is True and auth.anonymous_allowed(f"/api/order-links/{tok}", "GET") is True
    assert auth.anonymous_allowed(f"/api/order-links/{tok}", "POST") is False
    assert auth.anonymous_allowed("/api/order-links/") is False and auth.anonymous_allowed("/api/order-links") is False
