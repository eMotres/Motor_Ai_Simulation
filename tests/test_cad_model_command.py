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
        if method == "POST" and path.startswith("api/cad-editor/projects/"):
            return 200, json.dumps({"id": "model-example", "version": 3, "for_work": True}).encode()
        return 200, json.dumps({"id": "model-example", "version": "v0003.sc", "based_on": "v0002.sc"}).encode()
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


def test_new_project_model_posts_design_and_session(site, tmp_path, capsys):
    f = tmp_path / "new.json"
    f.write_text('{"features": []}', encoding="utf-8")
    assert C.main(["new", "project/example", str(f), "--title", "Assembly", "--note", "seed", "--session", "S"], site) == 0
    assert site.asked[-1] == ("POST", "api/cad-editor/projects/project%2Fexample/models",
                              {"title": "Assembly", "text": '{"features": []}', "note": "seed", "session": "S"})
    assert capsys.readouterr().out.strip() == "created model model-example version v0003.sc"


def test_new_uses_environment_session_and_rejects_oversize(site, tmp_path, monkeypatch):
    f = tmp_path / "new.json"
    f.write_text('{"features": []}', encoding="utf-8")
    monkeypatch.setenv("AGENT_SESSION", "env-session")
    assert C.main(["new", "project", str(f), "--title", "A", "--note", "N"], site) == 0
    assert site.asked[-1][2]["session"] == "env-session"
    monkeypatch.setattr(C, "MAX_DESIGN", 4)
    assert C.main(["new", "project", str(f), "--title", "A", "--note", "N"], site) == 1
    assert len(site.asked) == 1


def test_new_reports_write_lease_refusal_on_one_line(site, tmp_path, capsys):
    f = tmp_path / "new.json"
    f.write_text('{"features": []}', encoding="utf-8")
    def refuse(path, method="GET", body=None):
        raise urllib.error.HTTPError(path, 403, "Forbidden", {}, io.BytesIO(b'{"detail":"production_lease"}'))
    assert C.main(["new", "project", str(f), "--title", "A", "--note", "N"], refuse) == 1
    assert capsys.readouterr().err.rstrip().endswith("refused (403): production_lease")


def test_new_reuses_design_validation_and_does_not_send_invalid_file(site, tmp_path):
    f = tmp_path / "packed.sc"
    f.write_bytes(b"PK\x03\x04")
    assert C.main(["new", "project/example", str(f), "--title", "A", "--note", "N"], site) == 1
    assert site.asked == []


def test_new_requires_title_note_and_has_no_visibility_override(site, tmp_path):
    f = tmp_path / "new.json"
    f.write_text('{"features": []}', encoding="utf-8")
    with pytest.raises(SystemExit):
        C.main(["new", "project", str(f), "--note", "N"], site)
    with pytest.raises(SystemExit):
        C.main(["new", "project", str(f), "--title", "A"], site)
    with pytest.raises(SystemExit):
        C.main(["new", "project", str(f), "--title", "A", "--note", "N", "--for-work", "false"], site)
    assert site.asked == []


def test_new_refuses_incomplete_success_response_without_claiming_creation(tmp_path, capsys):
    f = tmp_path / "new.json"
    f.write_text('{"features": []}', encoding="utf-8")

    for answer in ([], {"id": "model-example", "version": "v0001.sc"},
                   {"id": "model-example"}, {"version": 1}, {"id": "", "version": 1}):
        def call(path, method="GET", body=None):
            return 200, json.dumps(answer).encode()

        assert C.main(["new", "project", str(f), "--title", "A", "--note", "N"], call) == 1
        captured = capsys.readouterr()
        assert not captured.out
        assert "check cad-model list before retrying" in captured.err


def test_new_read_only_lease_stops_before_network(tmp_path, monkeypatch, capsys):
    f = tmp_path / "new.json"
    f.write_text('{"features": []}', encoding="utf-8")
    monkeypatch.setenv("MOTRES_AGENT_READONLY", "1")
    monkeypatch.setenv("MOTRES_API", "https://example.invalid")
    monkeypatch.setenv("MOTRES_AGENT_KEY", "synthetic-test-key")
    opened = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: opened.append((a, k)))
    assert C.main(["new", "project", str(f), "--title", "A", "--note", "N"]) == 1
    assert opened == []
    assert "read-only lease" in capsys.readouterr().err


def test_new_is_refused_by_production_lease_gate():
    assert C.agent_account.production_refusal("POST", "/api/cad-editor/projects/project/models") is not None


def test_rename_uses_linked_project_and_exact_body(capsys):
    asked = []
    def call(path, method="GET", body=None):
        asked.append((method, path, json.loads(body) if body else None))
        if method == "GET":
            return 200, json.dumps({"models": [{"id": "model/id", "projects": ["project/id"]}]}).encode()
        return 200, b"{}"
    assert C.main(["rename", "model/id", "--title", "Revised plate"], call) == 0
    assert asked == [("GET", C.BASE, None),
                     ("PATCH", "api/projects/project%2Fid/cad/models/model%2Fid", {"title": "Revised plate"})]
    assert capsys.readouterr().out.strip() == "renamed model/id"


@pytest.mark.parametrize("code,detail", [(403, "Editing permission is required"), (404, "Not found"),
                                           (422, "title is required")])
def test_rename_reports_refusal(code, detail, capsys):
    def call(path, method="GET", body=None):
        if method == "GET":
            return 200, b'{"models":[{"id":"model","projects":["project"]}]}'
        raise urllib.error.HTTPError(path, code, "Refused", {}, io.BytesIO(json.dumps({"detail": detail}).encode()))
    assert C.main(["rename", "model", "--title", "X"], call) == 1
    assert f"refused ({code}): {detail}" in capsys.readouterr().err


def test_put_title_renames_only_after_version_is_saved(tmp_path, capsys):
    design = tmp_path / "design.json"
    design.write_text('{"features": []}', encoding="utf-8")
    asked = []
    def call(path, method="GET", body=None):
        asked.append((method, path))
        if method == "PUT":
            return 200, b'{"version":"v0002.sc","based_on":"v0001.sc"}'
        if method == "GET":
            return 200, b'{"models":[{"id":"model","projects":["project"]}]}'
        return 200, b"{}"
    assert C.main(["put", "model", str(design), "--based-on", "v0001.sc", "--note", "next",
                   "--title", "Revised plate"], call) == 0
    assert asked == [("PUT", "api/cad-editor/models/model"), ("GET", C.BASE),
                     ("PATCH", "api/projects/project/cad/models/model")]
    assert "stored as v0002.sc" in capsys.readouterr().out


@pytest.mark.parametrize("failure", ["patch403", "patch404", "patch422", "list", "missing", "malformed"])
def test_put_reports_saved_version_when_rename_fails(tmp_path, capsys, failure):
    design = tmp_path / "design.json"
    design.write_text('{"features": []}', encoding="utf-8")
    asked = []
    def call(path, method="GET", body=None):
        asked.append(method)
        if method == "PUT":
            return 200, b'{"version":"v0002.sc","based_on":"v0001.sc"}'
        if method == "GET":
            if failure == "list":
                raise urllib.error.HTTPError(path, 403, "Forbidden", {}, io.BytesIO(b'{"detail":"read refused"}'))
            if failure == "missing":
                return 200, b'{"models":[]}'
            if failure == "malformed":
                return 200, b'{"models":{}}'
            return 200, b'{"models":[{"id":"model","projects":["project"]}]}'
        code = int(failure[-3:])
        raise urllib.error.HTTPError(path, code, "Refused", {}, io.BytesIO(b'{"detail":"rename refused"}'))
    assert C.main(["put", "model", str(design), "--based-on", "v0001.sc", "--note", "next",
                   "--title", "Bad"], call) == 1
    captured = capsys.readouterr()
    assert "stored as v0002.sc" in captured.out
    assert "version IS saved, but the title is not" in captured.err
    assert asked[0] == "PUT"


def test_failed_put_never_looks_up_or_renames(tmp_path):
    design = tmp_path / "design.json"
    design.write_text('{"features": []}', encoding="utf-8")
    asked = []
    def call(path, method="GET", body=None):
        asked.append(method)
        raise urllib.error.HTTPError(path, 409, "Conflict", {}, io.BytesIO(b'{"detail":"stale version"}'))
    assert C.main(["put", "model", str(design), "--based-on", "v0001.sc", "--note", "next",
                   "--title", "Revised plate"], call) == 1
    assert asked == ["PUT"]


def test_rename_read_only_lease_blocks_patch_before_network(monkeypatch, capsys):
    monkeypatch.setenv("MOTRES_AGENT_READONLY", "1")
    monkeypatch.setenv("MOTRES_API", "https://example.invalid")
    monkeypatch.setenv("MOTRES_AGENT_KEY", "synthetic-test-key")
    opened = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: opened.append((a, k)))
    def call(path, method="GET", body=None):
        if method == "GET":
            return 200, b'{"models":[{"id":"model","projects":["project"]}]}'
        return C.agent_account.api_bytes(path, method, body=body)
    assert C.main(["rename", "model", "--title", "Revised plate"], call) == 1
    assert opened == [] and "read-only lease" in capsys.readouterr().err


def test_project_rename_is_not_on_production_lease_path_list():
    assert C.agent_account.production_refusal("PATCH", "/api/projects/project/cad/models/model") is not None
