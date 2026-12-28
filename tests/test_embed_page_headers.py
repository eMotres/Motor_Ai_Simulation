"""Framing: one project and one production may be framed, and only by the chat; every other page stays closed (deploy/nginx.conf)."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONF = (ROOT / "deploy" / "nginx.conf").read_text(encoding="utf-8")
CHAT = 'add_header Content-Security-Policy "frame-ancestors https://chat.aerostator.com" always;'


def _locations(conf: str):
    """(name, body without the nested locations, nested?) of every location block, by counting braces of the uncommented text."""
    conf = re.sub(r"(?m)^\s*#.*$", "", conf)
    out = []
    for m in re.finditer(r"location ((?:=|~\*?|\^~)?\s*\S+) \{\n", conf):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(conf[i], 0)
            i += 1
        body = conf[m.end():i - 1]
        while re.search(r"location [^\n]+ \{\n[^{}]*\}", body):
            body = re.sub(r"location [^\n]+ \{\n[^{}]*\}", "", body)
        out.append((m.group(1), body))
    return out


# the CAD editor's own files: framed by our own page, which the chat may frame; checked by themselves below
EDITOR = re.search(r"    location \^~ /cad-editor/ \{\n.*?\n    \}\n", CONF, re.S).group(0)
LOCATIONS = _locations(CONF.replace(EDITOR, ""))
FRAMED = {name: body for name, body in LOCATIONS if "frame-ancestors" in body}
PATTERNS = [re.compile(n.split(None, 1)[1]) for n in FRAMED if n.startswith("~")]


def _may_be_framed(path: str) -> bool:
    return path.startswith("/embed/project/") or any(p.search(path) for p in PATTERNS)


def test_three_places_and_only_the_chat():
    assert len(FRAMED) == 3 and "^~ /embed/project/" in FRAMED and len(PATTERNS) == 2, list(FRAMED)
    assert CONF.replace(EDITOR, "").count("frame-ancestors") == 3
    for name, body in FRAMED.items():
        assert CHAT in body, name
        assert "X-Frame-Options" not in body, name
        assert "nosniff" in body and "try_files /index.html =404;" in body, name


def test_no_other_location_may_be_framed():
    # the CAD editor's own files stand in our own page, and that page may stand in the chat's frame: these two addresses and nobody else
    assert set(re.findall(r"frame-ancestors ([^;\"]+)", EDITOR)) == {"'self' https://chat.aerostator.com"} and "X-Frame-Options" not in EDITOR
    assert EDITOR.count("nosniff") == EDITOR.count("frame-ancestors") == 4
    options = re.findall(r"add_header X-Frame-Options (\S+)", CONF.replace(EDITOR, ""))
    assert options and set(options) == {"DENY"}
    # nginx drops inherited headers in a location that has its own add_header: a page location must repeat DENY
    for name, body in LOCATIONS:
        if "/index.html" in body and "add_header" in body and name not in FRAMED and "cad-editor" not in name:
            assert "X-Frame-Options DENY" in body, name


def _web_list(name: str):
    ts = (ROOT / "web" / "src" / "lib" / "appLink.ts").read_text(encoding="utf-8")
    return re.findall(r"'([^']+)'", re.search(r"export const %s = \[([^\]]*)\]" % name, ts).group(1))


def test_the_framed_addresses_are_the_app_s_own_lists():
    """A new view or tab stays closed until it is written here and in the configuration."""
    for name, start in (("PROJECT_VIEWS", "^/projects/"), ("PRODUCTION_TABS", "^/production/")):
        pattern = next(p.pattern for p in PATTERNS if p.pattern.startswith(start))
        assert re.findall(r"\(\?:/\(\?:([^)]*)\)\)", pattern)[0].split("|") == _web_list(name), name
    for view in _web_list("PROJECT_VIEWS"):
        assert _may_be_framed(f"/projects/p-1/{view}")
    for tab in _web_list("PRODUCTION_TABS"):
        assert _may_be_framed(f"/production/CIANO14 40 new/L12/{tab}")


@pytest.mark.parametrize("path", [
    "/", "/index.html", "/zh-cn/", "/projects", "/projects/", "/production/", "/production/a", "/production/a/b/secrets", "/production/a/b/bom/x",
    "/projects/p-1/admin", "/projects/p-1/members", "/projects/P-1", "/projects/p-1/motors/x", "/oauth/authorize", "/agent-consent", "/preferences",
    "/terms", "/privacy", "/platform-agreement", "/motor-names", "/invite", "/admin", "/api/projects/p-1", "/api/production/a/b", "/x/projects/p-1",
])
def test_these_stay_closed(path):
    assert not _may_be_framed(path)
