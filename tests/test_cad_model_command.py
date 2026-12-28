"""scripts/agents/cad_model.py: which request each word of the command makes, and what it refuses before asking the site."""
from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "agents"))
import cad_model as C  # noqa: E402

ROWS = [{"version": "v0002.sc", "format": "json", "at": "2026-01-02T00:00:00Z", "author": "a", "note": "n"},
        {"version": "v0001.sc", "format": "sc", "at": "2026-01-01T00:00:00Z", "author": "", "note": ""}]


def test_list_keeps_general_columns_and_appends_project_ids(capsys):
    def call(path, method="GET", body=None):
        return 200, json.dumps({"models": [
            {"id": "motor", "version": "v0002.sc", "title": "Motor"},
            {"id": "prj-example", "version": "v0001.sc", "title": "Project", "projects": ["prj-a", "prj-b"]},
        ]}).encode()

    assert C.main(["list"], call) == 0
    assert capsys.readouterr().out.splitlines() == [
        "motor\tv0002.sc\tMotor",
        "prj-example\tv0001.sc\tProject\tprj-a,prj-b",
    ]


@pytest.fixture
def site():
    asked = []

    def call(path, method="GET", body=None):
        asked.append((method, path, json.loads(body) if body else None))
        if path.endswith("/history"):
            return 200, json.dumps({"versions": ROWS}).encode()
        if path.endswith("/file"):
            return 200, b"PK design"
        return 200, json.dumps({"version": "v0003.sc", "based_on": "v0002.sc"}).encode()
    call.asked = asked
    return call


def test_get_takes_the_newest_or_the_named_version(site, tmp_path, capsys):
    out = tmp_path / "m.sc"
    assert C.main(["get", "motor", "--out", str(out)], site) == 0 and out.read_bytes() == b"PK design"
    assert capsys.readouterr().out.startswith("v0002.sc\tjson")
    assert C.main(["get", "motor", "--version", "v0001.sc", "--out", str(out)], site) == 0
    assert site.asked[-1][1] == "api/cad-editor/models/motor/versions/v0001.sc/file"
    assert C.main(["get", "motor", "--version", "v0009.sc", "--out", str(out)], site) == 1


def test_put_and_return_name_the_version_they_start_from(site, tmp_path):
    f = tmp_path / "m.json"
    f.write_text('{"features": []}', encoding="utf-8")
    assert C.main(["put", "motor", str(f), "--based-on", "v0002.sc", "--note", "keys", "--session", "S"], site) == 0
    assert site.asked[-1] == ("PUT", "api/cad-editor/models/motor",
                              {"based_on": "v0002.sc", "session": "S", "text": '{"features": []}', "note": "keys"})
    assert C.main(["return", "motor", "v0001.sc", "--based-on", "v0002.sc", "--session", "S"], site) == 0
    assert site.asked[-1] == ("POST", "api/cad-editor/models/motor/return", {"based_on": "v0002.sc", "session": "S", "version": "v0001.sc"})
    with pytest.raises(SystemExit):
        C.main(["put", "motor", str(f), "--note", "no base"], site)


def test_project_ids_use_the_same_get_put_return_requests(site, tmp_path, capsys):
    out = tmp_path / "project.sc"
    assert C.main(["get", "prj-example", "--version", "v0001.sc", "--out", str(out)], site) == 0
    assert out.read_bytes() == b"PK design"
    assert capsys.readouterr().out.startswith("v0001.sc\tsc\t9 bytes\t")
    assert site.asked[-1][1] == "api/cad-editor/models/prj-example/versions/v0001.sc/file"
    f = tmp_path / "project.json"
    f.write_text('{"features": []}', encoding="utf-8")
    assert C.main(["put", "prj-example", str(f), "--based-on", "v0002.sc", "--note", "keys", "--session", "S"], site) == 0
    assert site.asked[-1] == ("PUT", "api/cad-editor/models/prj-example",
                              {"based_on": "v0002.sc", "session": "S", "text": '{"features": []}', "note": "keys"})
    assert C.main(["return", "prj-example", "v0001.sc", "--based-on", "v0002.sc", "--session", "S"], site) == 0
    assert site.asked[-1] == ("POST", "api/cad-editor/models/prj-example/return",
                              {"based_on": "v0002.sc", "session": "S", "version": "v0001.sc"})


def test_a_packed_file_is_not_sent_and_a_refusal_is_told(site, tmp_path, capsys):
    f = tmp_path / "m.sc"
    f.write_bytes(b"PK\x03\x04\xff")
    assert C.main(["put", "motor", str(f), "--based-on", "v0002.sc", "--note", "x"], site) == 1 and site.asked == []

    def refuse(path, method="GET", body=None):
        raise urllib.error.HTTPError(path, 409, "Conflict", {}, io.BytesIO(b'{"detail": "based_on is not the newest version"}'))
    assert C.main(["return", "motor", "v0001.sc", "--based-on", "v0001.sc"], refuse) == 1
    assert "not the newest version" in capsys.readouterr().err


def test_a_plain_or_structured_409_is_one_line(capsys):
    def structured(path, method="GET", body=None):
        raise urllib.error.HTTPError(path, 409, "Conflict\nextra", {}, io.BytesIO(
            b'{"detail": {"message": "busy\\nplease retry"}}'))

    assert C.main(["return", "prj-example", "v0001.sc", "--based-on", "v0001.sc"], structured) == 1
    err = capsys.readouterr().err
    assert "cad-model: refused (409): busy please retry" in err
    assert "\n" not in err.rstrip("\n")

    def plain(path, method="GET", body=None):
        raise urllib.error.HTTPError(path, 409, "Conflict", {}, io.BytesIO(b"busy\nplease retry"))

    assert C.main(["return", "prj-example", "v0001.sc", "--based-on", "v0001.sc"], plain) == 1
    err = capsys.readouterr().err
    assert "cad-model: refused (409): busy please retry" in err
    assert "\n" not in err.rstrip("\n")
