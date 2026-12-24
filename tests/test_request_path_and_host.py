"""An access check decides on the path the router reads, and a Host that is no plain host name is answered with 400."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, safe_paths
from motor_ai_sim.api import app

ROOT = Path(__file__).resolve().parents[1]
CONF = (ROOT / "deploy" / "nginx.conf").read_text(encoding="utf-8")

PLAIN = ["aerostator.com", "us.aerostator.com", "aerostator.com:443", "localhost:8001", "worker:8002", "deploy-api-blue-1:8001", "motres_api",
         "127.0.0.1:8080", "[::1]:8001"]
NOT_PLAIN = ["aerostator.com?", "aerostator.com#", "aerostator.com?x=1", "aerostator.com/x", "aerostator.com:443?", "aerostator.com:port",
             "user@aerostator.com", "aerostator.com%3F", "aerostator com", ""]


@pytest.fixture()
def closed(monkeypatch):
    """The door closed and the role table on, as on a server."""
    monkeypatch.setenv("PUBLIC_EXHIBIT", "0")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-request-path")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {"owner@example.com"})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)


def _gate_only() -> TestClient:
    """The gate in front of two routes, without the check of the Host."""
    a = FastAPI()
    a.get("/api/family/tree")(lambda: {"reached": True})
    a.post("/api/optimization/run")(lambda: {"reached": True})
    a.post("/api/motor-tests/{die}/{config}/compute")(lambda die, config: {"reached": True})
    auth.install_role_gate(a)
    return TestClient(a)


@pytest.mark.parametrize("host", PLAIN[:4] + NOT_PLAIN[:5])
@pytest.mark.parametrize("method, path, need", [("GET", "/api/family/tree", "user"), ("POST", "/api/optimization/run", None)])
def test_the_gate_reads_the_path_of_the_router(closed, host, method, path, need):
    r = _gate_only().request(method, path, headers={"Host": host})
    assert r.status_code == 401, (host, r.text)
    assert r.json()["required_role"] == (need or auth.required_role(method, path))


@pytest.mark.parametrize("name", ["L40", "L40%3Fx", "L40%23x"])
def test_an_encoded_character_in_a_name_does_not_shorten_the_path(closed, monkeypatch, name):
    monkeypatch.setenv("MOTRES_SOLVE_ADMIN_ONLY", "1")
    assert auth.required_role("POST", "/api/motor-tests/Die/L40/compute") == "admin"
    r = _gate_only().post(f"/api/motor-tests/Die/{name}/compute")
    assert r.status_code == 401 and r.json()["required_role"] == "admin"


@pytest.mark.parametrize("path", ["/api/health", "/api/family/tree", "/oauth/jwks", "/mcp", "/.well-known/openid-configuration", "/no-such-page"])
@pytest.mark.parametrize("host", NOT_PLAIN)
def test_a_host_that_is_no_plain_name_is_refused_everywhere(host, path):
    r = TestClient(app).get(path, headers={"Host": host})
    assert r.status_code == 400 and r.json()["detail"] == "rejected: Host is not a plain host name"


@pytest.mark.parametrize("host", PLAIN)
def test_plain_host_names_pass(host):
    assert TestClient(app).get("/api/health", headers={"Host": host}).status_code == 200


def test_one_host_or_none():
    assert safe_paths.host_problem([]) is None                                     # HTTP/1.0, a call inside the process
    assert safe_paths.host_problem([(b"host", b"a.example")]) is None
    assert safe_paths.host_problem([(b"host", b"a.example"), (b"host", b"a.example")])


def test_the_path_guard_follows_the_router(closed):
    """``/%61pi`` is ``/api`` for the router."""
    r = TestClient(app).get("/%61pi/catalog/cards/device/card?id=../x")
    assert r.status_code == 400 and "'..' segment" in r.json()["detail"]


def test_no_check_reads_a_rebuilt_address():
    used = [f"{p.relative_to(ROOT).as_posix()}:{i}" for p in (ROOT / "src" / "motor_ai_sim").rglob("*.py")
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"\brequest\.url\b(?!open)", line.split("#")[0])
            and "urllib" not in line]
    assert used == []


def test_nginx_refuses_the_same_hosts_before_any_location():
    rule = re.search(r'(?m)^    if \(\$host !~ "(\^\[[^"]+\$)"\) \{\n        return 400;\n    \}', CONF.replace("\r\n", "\n"))
    assert rule and CONF.index("$host !~") < re.search(r"(?m)^    location ", CONF).start()
    host = re.compile(rule.group(1))
    assert all(host.search(h.split(":")[0]) for h in PLAIN[:-1])                    # nginx takes the port off
    assert not any(host.search(h) for h in ("aerostator.com?", "aerostator.com#", "aerostator.com%3F", "aerostator com", ""))
