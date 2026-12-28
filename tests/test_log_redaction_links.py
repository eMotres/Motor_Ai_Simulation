"""A link that is itself a credential never reaches a log, nor does a secret inside the text of an exception (synthetic ids only)."""
from __future__ import annotations

import io
import logging
import re
from pathlib import Path

import pytest

from motor_ai_sim.log_redaction import RedactingFilter, redact

FAKE = "AbCdEf123456_-xyzFAKEID"
TOKEN = "q3JxFAKE.TOKEN-7Zt_9aa~b"


@pytest.mark.parametrize("path", [
    f"/api/auth/link/r/{FAKE}",
    f"/api/auth/link/v/{FAKE}",
    f"/api/auth/link/reset?t={FAKE}&lang=en",
    f"/api/auth/link/verify?lang=en&t={FAKE}",
    f"/?reset={FAKE}",
    f"/?lang=en&verify={FAKE}",
    f"/api/order-links/{FAKE}",
    f"/api/comm-prefs/{TOKEN}",
    f"/api/comm-prefs/{TOKEN}/unsubscribe",
    f"/api/digest/unsubscribe/p-abc123/{TOKEN}",
    f"/api/verification/reply/{TOKEN}",
    f"/api/verification/reply/{TOKEN}/document",
    f"/api/support/handoff/{FAKE}/create",
    f"/projects?new=spec&handoff={FAKE}",
    f"/api/newsletter/unsubscribe?t={TOKEN}",
    f"/?unsubscribe={TOKEN}",
    f"/v1beta/models?key={FAKE}",
])
def test_a_link_that_is_a_credential_is_redacted(path):
    out = redact(f"GET {path} HTTP/1.1")
    assert FAKE not in out and TOKEN not in out and "[REDACTED]" in out
    assert out.startswith("GET /") and out.endswith(" HTTP/1.1"), "what was asked for stays readable"


@pytest.mark.parametrize("prefix", ["emk_", "emo_", "emr_", "eoa_", "eor_", "mnode_", "mcnode_", "oq_"])
def test_every_token_we_issue_is_redacted(prefix):
    out = redact(f"refused {prefix}{FAKE}{FAKE} at the door")
    assert FAKE not in out and f"{prefix}[REDACTED] at the door" in out


@pytest.mark.parametrize("path", [
    "/api/auth/link/resend", "/api/auth/link/verify", "/api/projects/abc/thread?lang=en", "/build.json?t=1766570400000",
    "/api/me/comm-prefs", "/api/admin/comm-prefs/summary", "/api/support/handoff", "/api/projects/p1/orders/o-12/links",
    "/api/family/dies?tab=motors",
])
def test_an_ordinary_address_stays_as_it_is(path):
    assert redact(f"GET {path} HTTP/1.1") == f"GET {path} HTTP/1.1"


def test_cad_editor_ticket_never_appears_in_an_access_line():
    ticket = "a" * 43
    line = redact(f"GET /api/cad-editor/open/{ticket}/v0001.sc HTTP/1.1")
    assert ticket not in line
    assert "/api/cad-editor/open/[REDACTED]" in line


def test_the_access_line_keeps_its_five_fields():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:1", "GET", f"/api/auth/link/r/{FAKE}", "1.1", 200), None)
    RedactingFilter().filter(rec)
    assert FAKE not in rec.getMessage() and len(rec.args) == 5


@pytest.fixture
def written():
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.addFilter(RedactingFilter())
    lg = logging.getLogger("test.redaction.traceback")
    lg.addHandler(handler)
    lg.propagate = False
    yield lg, buf
    lg.removeHandler(handler)


def test_the_text_of_an_exception_is_redacted_too(written):
    lg, buf = written
    try:
        raise ConnectionError(f"Max retries exceeded with url: /x?token={FAKE} from 203.0.113.9")
    except ConnectionError:
        lg.exception("the call failed")
    out = buf.getvalue()
    assert "Traceback" in out and "ConnectionError" in out and "the call failed" in out
    assert FAKE not in out and "203.0.113.9" not in out


def test_a_record_without_an_exception_gets_no_traceback(written):
    lg, buf = written
    lg.error("plain", exc_info=True)                        # nothing is being handled: (None, None, None)
    lg.error("second")
    assert "plain" in buf.getvalue() and "second" in buf.getvalue()


def test_the_web_server_writes_the_same_links_without_their_secret():
    """deploy/nginx.conf: the container's access log (docker logs) names the page, never the query or the id of a link."""
    text = (Path(__file__).resolve().parents[1] / "deploy" / "nginx.conf").read_text(encoding="utf-8")
    block = re.search(r"map \$request_uri \$motres_log_uri \{(.*?)\n\}", text, re.S).group(1)
    rules = [(re.compile(a.replace("(?<", "(?P<")), b) for a, b in re.findall(r'"~([^"]+)"\s+"?([^";]+)"?;', block)]
    assert len(rules) == 2

    def logged(uri):
        for rx, out in rules:                               # nginx takes the first regular expression that matches
            m = rx.search(uri)
            if m:
                return re.sub(r"\$(\w+)", lambda v: m.group(v.group(1)), out)
        return "-"

    for path in (f"/api/auth/link/r/{FAKE}", f"/api/auth/link/v/{FAKE}?lang=en", f"/api/order-links/{FAKE}", f"/api/comm-prefs/{TOKEN}/unsubscribe",
                 f"/api/digest/unsubscribe/p-abc123/{TOKEN}", f"/api/verification/reply/{TOKEN}/document", f"/api/support/handoff/{FAKE}/create",
                 f"/api/cad-editor/open/{FAKE}/v0001.sc"):
        assert logged(path).endswith("/[redacted]") and FAKE not in logged(path) and TOKEN not in logged(path), path
    assert logged(f"/?reset={FAKE}") == "/" and logged(f"/api/auth/link/reset?t={FAKE}") == "/api/auth/link/reset"
    assert logged("/production/a%20b/c/documents?since=1") == "/production/a%20b/c/documents"
    assert re.search(r"^\s*access_log /var/log/nginx/access\.log motres_safe;", text, re.M)
    fmt = re.search(r"log_format motres_safe (.*?);", text, re.S).group(1)
    for raw in ("$request ", "$request\"", "$request_uri", "$uri", "$args", "$query_string", "$http_referer", "$http_authorization", "$http_cookie"):
        assert raw not in fmt, raw


_PLAIN_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")


def test_a_signed_token_is_found_wherever_it_stands():
    """The pattern that reads a line once replaces exactly what its plain form replaces (generated lines, fixed seed)."""
    import random
    from motor_ai_sim import log_redaction as L
    bits = ["eyJ", "eyJabcde", "eyJab", "a", "-", "_", ".", " ", "\u00e9", "abcde", "abcdef-", "12345", "eyJhbGci.eyJzdWIi.c2lnbmF0", ".abcde", "-eyJabcdef",
            "xeyJabcdef", "\u00e9eyJabcdef", "\n", "=", "token=", "/", '"', "eyJeyJeyJ", "Bearer ", ":"]
    rnd, found = random.Random(11), 0
    for _ in range(20000):
        s = "".join(rnd.choice(bits) for _ in range(rnd.randint(1, 14)))
        want = _PLAIN_JWT.sub("[JWT]", s)
        assert L._JWT_RE.sub(r"\1[JWT]", s) == want, s
        found += want != s
    assert found > 1000, "the generated lines do hold tokens"
    assert redact("sent --eyJhbGci.eyJzdWIi.c2lnbmF0 twice") == "sent --[JWT] twice"


@pytest.mark.parametrize("unit", ["-eyJ", "eyJ", "eyJabcde", "eyJabcde.", ".eyJabcde", "a", "-", " "])
def test_a_long_line_costs_no_more_than_its_length(unit):
    import time
    t = time.process_time()
    redact("unknown key id '" + unit * (200000 // len(unit)) + "' (2 keys)")
    assert time.process_time() - t < 2.0


def test_the_note_about_a_foreign_sign_in_token_is_short(monkeypatch, caplog):
    import base64
    import json
    from motor_ai_sim import auth as A
    pytest.importorskip("jwt")

    def part(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    monkeypatch.setattr(A, "GOOGLE_CLIENT_ID", "this-client")
    monkeypatch.setattr(A, "_google_keys", lambda force=False: {"known": object()})
    for head, load in (({"alg": "RS256", "kid": "k" * 5000}, {}), ({"alg": "RS256", "kid": "known"}, {"aud": "a" * 5000})):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=A.logger.name):
            assert A._verify_google_token(part(head) + "." + part(load) + ".c2lnbmF0dXJl") is None
        lines = [r.getMessage() for r in caplog.records if "google verify" in r.getMessage()]
        assert len(lines) == 1 and len(lines[0]) < 700, lines
