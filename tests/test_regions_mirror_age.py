"""The alarm for a copy of the library that stands still (docs/regions/INSTALL_US_MIRROR.md section 2b)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from motor_ai_sim.regions import catalog_manifest as CM
from motor_ai_sim.regions import catalog_mirror as MI
from motor_ai_sim.regions import mirror_age as MA

ROOT = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000.0
H = 3600.0


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv(MI.ENV_DIR, str(tmp_path))
    monkeypatch.delenv(MI.ENV_STATE, raising=False)
    monkeypatch.setenv("MOTRES_RSYNC_FILTER_FILE", str(tmp_path / "list.include"))
    monkeypatch.setenv("MOTRES_PEER_URL", "http://peer.invalid:8001")
    monkeypatch.setenv("MOTRES_PEER_HMAC_SECRET", "s" * 40)
    monkeypatch.setattr(MA.time, "time", lambda: NOW)

    def be(region, *, files=None, results=None, asked=None):
        monkeypatch.setenv("MOTRES_REGION", region)
        monkeypatch.setenv("MOTRES_PEER_REGION", "us" if region == "eu" else "eu")
        if files is not None:
            MI.save_state({"files": {"dies/A/die.yaml": {}}, "extracts": {"id": "x", "ts": NOW - (results or 0) * H}, "ts": NOW - files * H})
        if asked is not None:
            CM.write_rsync_filter({"files": {}})
            os.utime(tmp_path / "list.include", (NOW - asked * H,) * 2)
    return be


def test_a_copy_of_the_last_quarter_of_an_hour_is_fine(server, capsys):
    server("us", files=0.3, results=0.3)
    assert MA.main([]) == 0 and "ok" in capsys.readouterr().out
    server("eu", asked=0.3)
    assert MA.main([]) == 0


def test_files_that_stand_still_are_reported_with_the_reason(server, tmp_path, capsys):
    server("us", files=19 * 24, results=0.2)
    (tmp_path / "plan.json").write_text(json.dumps({"refuse": {"code": 2, "why": "the US copy has local edits"}}), encoding="utf-8")
    assert MA.main([]) == 1
    err = capsys.readouterr().err
    assert "19 days ago" in err and "local edits" in err and err.count("mirror age:") == 1


def test_saved_results_can_stand_still_alone(server, capsys):
    server("us", files=0.2, results=5)
    assert MA.main([]) == 1
    err = capsys.readouterr().err
    assert "saved results" in err and "5 h ago" in err and "files were" not in err


@pytest.mark.parametrize("text", [None, "", "{", "[]", '{"files": {}}'])
def test_a_missing_or_broken_record_is_an_alarm_too(server, tmp_path, text):
    server("us")
    if text is not None:
        (tmp_path / "catalog_mirror_state.json").write_text(text, encoding="utf-8")
    assert MA.main([]) == 1


def test_the_first_server_sees_that_the_second_one_stopped_asking(server, capsys):
    server("eu")
    assert MA.main([]) == 1 and "never" in capsys.readouterr().err
    server("eu", asked=3)
    assert MA.main([]) == 1 and "3 h ago" in capsys.readouterr().err


def test_one_server_alone_has_nothing_to_look_at(server, monkeypatch):
    server("us")
    monkeypatch.delenv("MOTRES_PEER_URL")
    assert MA.main([]) == 0


def test_the_owner_is_told_once_then_daily_and_when_it_is_over(server):
    server("us")
    sent, works = [], [True]

    def send(note):
        if works[0]:
            sent.append(note)
        return {"sent": works[0]}
    why = ["The files were last compared with EU: 2 h ago."]
    assert MA.tell([], NOW, send=send) == "nothing to tell" and not sent
    works[0] = False
    assert MA.tell(why, NOW, send=send) == "mail failed"
    works[0] = True
    assert MA.tell(why, NOW + 900, send=send) == "mailed"                            # a mail that failed is sent by the next pass
    assert why[0] in sent[0].text and why[0] in sent[0].html and "out of date" in sent[0].subject
    assert MA.tell(why, NOW + 1800, send=send) == "told already" and len(sent) == 1
    assert MA.tell(why, NOW + 900 + 86400, send=send) == "mailed" and len(sent) == 2
    assert MA.tell([], NOW + 900 + 2 * 86400, send=send) == "mailed"
    assert "up to date again" in sent[2].subject and "2 days" in sent[2].text
    assert MA.tell([], NOW + 900 + 3 * 86400, send=send) == "nothing to tell" and len(sent) == 3


def test_without_mail_nothing_is_sent(server, monkeypatch):
    server("us")
    monkeypatch.setattr(MA, "tell", lambda *a, **k: pytest.fail("a mail without --mail"))
    assert MA.main([]) == 1


def test_the_units_run_the_check_on_both_servers():
    svc = (ROOT / "deploy/systemd/motres-catalog-mirror-age.service").read_text(encoding="utf-8")
    code = re.sub(r"^#.*", "", svc, flags=re.M)
    assert "exec api python -m motor_ai_sim.regions.mirror_age --max-min 60 --mail" in code
    assert "ConditionPathExists" not in code and "SuccessExitStatus" not in code      # EU too, and "too old" is a failure
    timer = (ROOT / "deploy/systemd/motres-catalog-mirror-age.timer").read_text(encoding="utf-8")
    assert "Unit=motres-catalog-mirror-age.service" in timer and "OnCalendar=*:08/15" in timer
    assert "motres-catalog-mirror-age.timer" in (ROOT / "docs/regions/INSTALL_US_MIRROR.md").read_text(encoding="utf-8")
