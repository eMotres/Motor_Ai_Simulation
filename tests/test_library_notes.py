"""The nightly question "is there a new notice about the software that runs here" (``motor_ai_sim.library_notes``)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from motor_ai_sim import library_notes as LN

ROOT = Path(__file__).resolve().parents[1]
NOW, DAY = 1_800_000_000.0, 86400.0
FILL = ["api\tPyPI\tfiller-%d\t1.0\n" % i for i in range(LN.FEWEST)]
RUNS = FILL + ["api\tPyPI\tSome_Lib\t2.0\n", "worker\tPyPI\tsome-lib\t2.0\n", "pages\tnpm\tbuilder\t7.0\tbuild\n", "web\tBitnami\tnginx\t1.0\n",
               "api\tPyPI\tmotres-erp\t1.0\n", "a line that is not one\n"]


class Lists:
    """osv.dev and CISA in one dictionary; ``asked`` = what left the server."""

    def __init__(self):
        self.notices, self.attacked, self.asked, self.down = {}, [], [], False

    def add(self, name, ident, grade="HIGH", cve=None, fixed="2.1", **more):
        self.notices[ident] = {"id": ident, "aliases": [cve] if cve else [], "summary": "text of " + ident, "affected": [
            {"package": {"name": name}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": fixed}]}]}],
            "database_specific": {"severity": grade} if grade else {}, **more}

    def __call__(self, url, body=None):
        if self.down:
            raise OSError("no route")
        if url == LN.ATTACKED:
            return {"vulnerabilities": [{"cveID": c} for c in self.attacked]}
        if body is None:
            return self.notices[url.rsplit("/", 1)[1]]
        self.asked += [q["package"]["name"] for q in body["queries"]]
        return {"results": [{"vulns": [{"id": i} for i, n in self.notices.items() if n["affected"][0]["package"]["name"] == q["package"]["name"]]}
                            for q in body["queries"]]}


@pytest.fixture
def night(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_OWNER_REPORT_ROOT", str(tmp_path))
    lists, mails, day = Lists(), [], [0]

    def go(*, mail=True, sent=True, lines=RUNS):
        """One night: ``(exit code, the mail or None)``."""
        n = len(mails)
        code = LN.run(lines, NOW + day[0] * DAY, mail=mail, http=lists, send=lambda m: mails.append(m) or {"sent": sent}, say=lambda s: None)
        day[0] += 1
        return code, (mails[n] if len(mails) > n else None)
    return lists, go


def test_the_first_night_takes_stock_and_a_quiet_night_says_nothing(night):
    lists, go = night
    lists.add("some-lib", "GHSA-old", "CRITICAL", "CVE-2026-1")
    code, mail = go()
    assert code == 0 and "has started" in mail.subject and "today: 1." in mail.text
    assert go() == (0, None)
    assert "some-lib" in lists.asked and not [n for n in lists.asked if "motres" in n], "our own packages are not asked about"


def test_a_new_serious_notice_is_told_once_and_its_twin_never(night):
    lists, go = night
    go()
    lists.add("some-lib", "GHSA-new", "CRITICAL", "CVE-2026-2")
    lists.add("some-lib", "PYSEC-new", "", "CVE-2026-2")
    code, mail = go()
    assert code == 0 and mail.subject == "New software notices: 1"
    assert "some-lib 2.0 (api, worker): CVE-2026-2, critical, repaired in 2.1. text of GHSA-new" in mail.text
    assert go() == (0, None)
    lists.add("some-lib", "PYSEC-later", "", "CVE-2026-2")
    assert go() == (0, None), "the second list writes about the same fault a day later"


def test_lesser_and_build_only_notices_stay_quiet_until_they_are_used_in_attacks(night):
    lists, go = night
    go()
    lists.add("nginx", "BIT-low", "Medium", "CVE-2026-3")
    lists.add("builder", "GHSA-tool", "CRITICAL", "CVE-2026-4")
    lists.add("some-lib", "GHSA-gone", "HIGH", "CVE-2026-5", withdrawn="2026-12-01")
    assert go() == (0, None)
    lists.attacked = ["CVE-2026-4", "CVE-1999-1"]
    code, mail = go()
    assert mail.subject == "New software notices: 1, 1 of them used in attacks"
    assert "USED IN ATTACKS NOW: builder 7.0 (pages, only for building the pages): CVE-2026-4, critical" in mail.text
    assert go() == (0, None)
    lists.add("builder", "MAL-1", "", None)
    assert "MALICIOUS PACKAGE: builder 7.0" in go()[1].text


def test_a_mail_that_failed_is_told_the_next_night(night):
    lists, go = night
    go()
    lists.add("some-lib", "GHSA-new", "HIGH", "CVE-2026-2")
    assert go(sent=False)[0] == 1
    code, mail = go()
    assert code == 0 and "CVE-2026-2" in mail.text


def test_looking_only_sends_and_remembers_nothing(night, tmp_path):
    lists, go = night
    lists.add("some-lib", "GHSA-old")
    assert go(mail=False) == (0, None) and not (tmp_path / "library_notes.json").exists()


def test_three_nights_without_an_answer_are_told(night):
    lists, go = night
    go()
    lists.down = True
    assert [go() for _ in range(3)] == [(1, None)] * 3
    code, mail = go()
    assert code == 1 and mail.subject == "Nobody has looked for new software notices for 4 days"
    lists.down = False
    assert go() == (0, None)
    assert go(lines=RUNS[:3])[0] == 1, "a list that is cut off is no list"


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="needs a Linux shell")
def test_the_host_writes_down_names_and_versions(tmp_path):
    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/bash
case "$1 $2 $3" in
  "ps --format "*) printf 'deploy-api-blue-1\\nagentjob-x\\ndeploy-web-1\\nstatistics-1\\ndatabase-1\\n';;
  "exec deploy-api-blue-1 python3") shift 2; exec "$PYTHON" "${@:2}";;
  "exec deploy-web-1 nginx") echo "nginx version: nginx/1.30.9" >&2;;
  "exec statistics-1 node") echo "v22.23.4";;
  "exec database-1 postgres") echo "postgres (PostgreSQL) 17.6 (Debian 17.6-1.pgdg13+1)";;
  *) echo "OCI runtime exec failed: no such file"; exit 126;;
esac
""", newline="\n")
    docker.chmod(0o755)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package-lock.json").write_text(json.dumps({"packages": {
        "": {"name": "ours", "version": "1.0.0"}, "node_modules/react": {"version": "19.0.0"}, "node_modules/a/node_modules/@b/c": {"version": "2.0.0"},
        "node_modules/vite": {"version": "7.3.8", "dev": True}, "node_modules/ours-too": {"link": True, "resolved": "tools"}}}))
    env = dict(os.environ, DOCKER=str(docker), PYTHON=sys.executable, MOTRES_APP=str(tmp_path))
    out = subprocess.run(["bash", str(ROOT / "deploy" / "library_notes.sh")], env=env, capture_output=True, text=True, timeout=120).stdout
    got = LN.read_list(out.splitlines())
    assert {k[:2] for k in got} >= {("PyPI", "pytest"), ("Bitnami", "python")}
    assert {k: v["places"] for k, v in got.items() if k[0] == "Bitnami" and k[1] != "python"} == {
        ("Bitnami", "nginx", "1.30.9"): ["deploy-web-1"], ("Bitnami", "node", "22.23.4"): ["statistics-1"],
        ("Bitnami", "postgresql", "17.6"): ["database-1"]}
    assert {k[1:]: v["build"] for k, v in got.items() if k[0] == "npm"} == {("react", "19.0.0"): False, ("@b/c", "2.0.0"): False, ("vite", "7.3.8"): True}
    assert "agentjob" not in out and "OCI" not in str(got)


def test_the_unit_hands_the_list_to_the_application():
    unit = (ROOT / "deploy" / "systemd" / "motres-library-notes.service").read_text(encoding="utf-8")
    assert "library_notes.sh | bash bluegreen.sh exec api python -m motor_ai_sim.library_notes --mail" in unit and "pipefail" in unit
    assert "Unit=motres-library-notes.service" in (ROOT / "deploy" / "systemd" / "motres-library-notes.timer").read_text(encoding="utf-8")
