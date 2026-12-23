"""Framing: one read-only address may be framed, and only by the chat; every other page stays closed (deploy/nginx.conf)."""
import re
from pathlib import Path

CONF = (Path(__file__).resolve().parents[1] / "deploy" / "nginx.conf").read_text(encoding="utf-8")
BLOCK = re.search(r"location \^~ /embed/project/ \{(.*?)\n    \}", CONF, re.S)


def test_only_the_chat_may_frame_the_project_page():
    assert BLOCK
    body = BLOCK.group(1)
    assert 'Content-Security-Policy "frame-ancestors https://chat.aerostator.com" always' in body
    assert "X-Frame-Options" not in body
    assert "nosniff" in body and "try_files /index.html =404;" in body


def test_no_other_location_may_be_framed():
    rest = CONF.replace(BLOCK.group(0), "")
    assert "chat.aerostator.com" not in rest.replace("https://chat.aerostator.com/api", "")
    options = re.findall(r"add_header X-Frame-Options (\S+)", rest)
    assert options and set(options) == {"DENY"}
    # nginx drops inherited headers in a location that has its own add_header: a page location must repeat DENY
    for name, body in re.findall(r"location ([^{]+)\{(.*?)\n    \}", rest, re.S):
        if "/index.html" in body and "add_header" in body:
            assert "X-Frame-Options DENY" in body, name
