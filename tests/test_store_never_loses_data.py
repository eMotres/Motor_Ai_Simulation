"""A write to a small JSON store never starts from a document that could not be read, and never leaves half a file.

Before: ``mutate_json`` read the store through the tolerant reader ("a broken file is empty"), so ONE unreadable moment -
too many open files, a permission problem, a half-saved hand edit - replaced the whole store with the single new entry
and answered "saved".
"""
from __future__ import annotations

import errno
import json
from pathlib import Path

import pytest

from motor_ai_sim import json_store as JS


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(JS, "_STRICT_READ_WAIT_S", 0.0, raising=False)


FULL = {"a": {"x": 1}, "b": {"x": 2}}


def _store(tmp_path) -> Path:
    p = tmp_path / "store.json"
    p.write_text(json.dumps(FULL), encoding="utf-8")
    return p


def _add(doc):
    doc["new"] = {"x": 3}


def test_a_broken_store_is_not_overwritten(tmp_path):
    p = tmp_path / "store.json"
    broken = json.dumps(FULL)[:-5]
    p.write_text(broken, encoding="utf-8")
    with pytest.raises(OSError):
        JS.mutate_json(p, _add, default={})
    assert p.read_text(encoding="utf-8") == broken
    assert [f.name for f in tmp_path.iterdir()] == ["store.json"]


@pytest.mark.parametrize("err", [errno.EMFILE, errno.EACCES, errno.EIO])
def test_a_store_that_cannot_be_opened_is_not_overwritten(tmp_path, monkeypatch, err):
    p = _store(tmp_path)
    real = Path.read_text

    def _fail(self, *a, **k):
        if self.name == "store.json":
            raise OSError(err, "simulated")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", _fail)
    with pytest.raises(OSError):
        JS.mutate_json(p, _add, default={})
    monkeypatch.undo()
    assert json.loads(p.read_text(encoding="utf-8")) == FULL


def test_a_moment_of_trouble_is_waited_out(tmp_path, monkeypatch):
    """A hand edit or a copy that is half way through the file: the write waits for the whole document."""
    p = _store(tmp_path)
    real, calls = Path.read_text, []

    def _once(self, *a, **k):
        if self.name == "store.json" and not calls:
            calls.append(1)
            return real(self, *a, **k)[:-5]
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", _once)
    out = JS.mutate_json(p, _add, default={})
    assert out == {**FULL, "new": {"x": 3}} and calls


def test_a_missing_or_empty_store_starts_from_the_default(tmp_path):
    p = tmp_path / "store.json"
    assert JS.mutate_json(p, _add, default={"v": 1}) == {"v": 1, "new": {"x": 3}}
    q = tmp_path / "empty.json"
    q.write_text("", encoding="utf-8")
    assert JS.mutate_json(q, _add, default={}) == {"new": {"x": 3}}


def test_the_reader_still_shows_a_broken_store_as_empty(tmp_path):
    p = tmp_path / "store.json"
    p.write_text("{ broken", encoding="utf-8")
    assert JS.read_json(p, default={}) == {}


def test_a_full_disk_keeps_the_old_document_and_leaves_no_half_file(tmp_path, monkeypatch):
    from motor_ai_sim import private_files
    p = _store(tmp_path)

    def _full(path, text, encoding="utf-8"):
        Path(path).write_text(text[: len(text) // 2], encoding=encoding)
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(private_files, "write_private_text", _full)
    with pytest.raises(OSError):
        JS.mutate_json(p, _add, default={})
    assert json.loads(p.read_text(encoding="utf-8")) == FULL
    assert [f.name for f in tmp_path.iterdir()] == ["store.json"]


def test_two_writers_never_share_a_temporary_file(tmp_path, monkeypatch):
    names, real = [], JS.os.replace

    def _spy(src, dst):
        names.append(Path(src).name)
        return real(src, dst)
    monkeypatch.setattr(JS.os, "replace", _spy)
    p = tmp_path / "store.json"
    JS.atomic_write_json(p, {"n": 1})
    JS.atomic_write_json(p, {"n": 2})
    assert len(set(names)) == 2 and all(n.startswith("store.json.") and n.endswith(".tmp") for n in names)


def test_the_answer_says_that_nothing_was_changed():
    from fastapi import APIRouter
    from fastapi.testclient import TestClient

    from motor_ai_sim.api import app
    r = APIRouter()

    @r.get("/api/health/store-probe")
    def _probe():
        raise JS.StoreUnreadable("store.json cannot be read (JSONDecodeError); nothing was changed")
    before = list(app.router.routes)
    app.include_router(r)
    app.router.routes.insert(0, app.router.routes.pop())
    try:
        res = TestClient(app, raise_server_exceptions=False).get("/api/health/store-probe")
    finally:
        app.router.routes[:] = before
    assert res.status_code == 503, res.text
    assert "nothing was changed" in res.json()["detail"]
