"""A message of a production has the length limit of the project discussion, and the addresses in a text are found in a time that grows with its length.  Generic data."""
from __future__ import annotations

import re
import time

import pytest

from motor_ai_sim.production import internal_text, routes as R, scope, store, translate as T
from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_order import URL, env  # noqa: F401

#: how addresses were found before: ordinary texts are read the same
BEFORE = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")


def text(n):
    return {"en": "a" * n, "zh": "", "src_lang": "en"}


@pytest.fixture(autouse=True)
def words(monkeypatch):
    monkeypatch.setattr(T, "translate_text", lambda *_a, **_k: "译文")


def test_a_message_and_a_proposal(env):  # noqa: F811
    post = lambda path, body: env["client"].post(URL + path, headers=env["oem_nda"], json=body)      # noqa: E731
    tid = post("/threads", {"part_id": "pt_shaft"}).json()["id"]
    before = store.load_file(DIE, CONFIG, "threads.json"), store.load_file(DIE, CONFIG, "proposals.json")
    for path, body in (("/threads/%s/messages" % tid, {"src_lang": "en"}), ("/proposals", {"part_id": "pt_shaft"})):
        for wrong in (text(R.MAX_MESSAGE + 1), {**text(1), "zh": "字" * (R.MAX_MESSAGE + 1)}):
            r = post(path, {**body, "text": wrong})
            assert r.status_code == 422 and "10000" in r.text
    assert (store.load_file(DIE, CONFIG, "threads.json"), store.load_file(DIE, CONFIG, "proposals.json")) == before
    assert post("/threads/%s/messages" % tid, {"src_lang": "en", "text": text(R.MAX_MESSAGE)}).status_code == 200
    assert post("/proposals", {"part_id": "pt_shaft", "text": text(R.MAX_MESSAGE)}).status_code == 200


@pytest.mark.parametrize("said", ["", "no address", "write to a.b@example.com, please", "a@example.com,b@example.org;c@example.net", "<person@example.com>", "x@y", "a@@b.com", "a@b.c", "a@b.co.uk.",
                                  "one@example.com1@example.com", "@example.com", "шайба: p@example.com，谢谢", "a b@c d.com"])
def test_ordinary_texts_are_read_as_before(said):
    for now in (scope._EMAIL, internal_text._EMAIL):
        assert [m.group(0) for m in now.finditer(said)] == [m.group(0) for m in BEFORE.finditer(said)]


def test_a_long_word():
    start = time.perf_counter()
    for long in ("a" * 100_000, "a" * 50_000 + "@", "a@" * 20_000, "a." * 50_000, "a@" + "a." * 40_000):
        scope.people({"text": long}, {"members": []}, "me@example.com")
        internal_text.strip({"text": long})
    assert time.perf_counter() - start < 3
    hidden = scope.people("x" * 200 + "person@example.com", {"members": []}, "me@example.com")
    assert "example.com" not in hidden and scope.LABEL_STAFF in hidden
