"""The package lists say the same everywhere, and the web framework they name bounds the forms it reads."""
from __future__ import annotations

import re
import time
from importlib.metadata import version
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
PIN = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[a-z,]+\])?==([^\s#;]+)", re.M)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pins(rel: str) -> dict:
    return {_norm(n): v for n, v in PIN.findall((ROOT / rel).read_text(encoding="utf-8"))}


def test_constraints_hold_every_pinned_requirement_at_the_same_number():
    want, have = _pins("requirements.txt"), _pins("constraints.txt")
    assert len(want) > 15 and {n: have.get(n) for n in want} == want


def test_every_requirement_has_a_number_in_the_constraints():
    names = {_norm(m) for m in re.findall(r"^([A-Za-z0-9_.-]+)", (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M)}
    assert len(names) > 25 and names <= set(_pins("constraints.txt"))


@pytest.mark.parametrize("rel", ["Dockerfile", "deploy/Dockerfile.api", "deploy/compute-worker/Dockerfile"])
def test_the_images_install_with_the_constraints(rel):
    path = ROOT / rel
    if not path.is_file():
        pytest.skip("%s is not in this copy" % rel)
    text = path.read_text(encoding="utf-8")
    runs = re.findall(r"^RUN pip install .*-r requirements\.txt.*$", text, re.M)
    assert runs and all("-c constraints.txt" in r for r in runs)
    assert re.search(r"^COPY .*requirements\.txt.*constraints\.txt", text, re.M)


@pytest.mark.parametrize("name", ["fastapi", "starlette", "pyjwt"])
def test_the_tests_run_with_the_pinned_version(name):
    assert version(name) == _pins("constraints.txt")[name]


@pytest.mark.parametrize("body, answer", [(b"a=&" * 80_000, 400), (b"a=&" * 200_000, 413), (b"a=" + b"b" * 3_000_000, 413)],
                         ids=["many fields", "many fields, long", "one long field"])
def test_a_form_beyond_the_bounds_is_refused_at_once(body, answer):
    """400: the library's bound on the number of fields; 413: ours on the length of a body without sign-in (body_limit.py)."""
    from motor_ai_sim.api import app
    t0 = time.monotonic()
    r = TestClient(app).post("/api/verification/reply/none", content=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == answer and time.monotonic() - t0 < 5
