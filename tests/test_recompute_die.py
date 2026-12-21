"""scripts/agents/recompute_die.py: the list of a die's 'older sheet' rows -> one background job per configuration (dry run by default).  Generic names only."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("recompute_die", Path(__file__).resolve().parents[1] / "scripts" / "agents" / "recompute_die.py")
rd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rd)

ROWS = [{"config": "L60", "duty": "peak", "kind": "coupled", "older_sheet": {"reason": "sheet changed"}},
        {"config": "L60", "duty": "rated", "kind": "mechanical", "older_sheet": {}},
        {"config": "L50", "duty": "peak", "kind": "coupled", "older_sheet": {}}]


class Fake:
    def __init__(self, out=""):
        self.calls, self.out = [], out

    def __call__(self, cmd):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=self.out, stderr="")


@pytest.fixture()
def jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(rd, "JOBS", tmp_path)
    return tmp_path


def rows_file(tmp_path, rows):
    p = tmp_path / "rows.json"
    p.write_text(json.dumps(rows), encoding="utf-8")
    return str(p)


def test_an_empty_list_is_nothing_to_recompute_and_creates_nothing(jobs, capsys):
    run = Fake()
    assert rd.main(["Generic Die 1", "--rows-file", rows_file(jobs, [])], run) == 0
    assert "nothing to recompute" in capsys.readouterr().out
    assert run.calls == [] and sorted(p.name for p in jobs.iterdir()) == ["rows.json"]


def test_the_dry_run_lists_one_job_per_configuration_and_writes_nothing(jobs, capsys):
    run = Fake()
    assert rd.main(["Generic Die 1", "--rows-file", rows_file(jobs, ROWS)], run) == 0
    out = capsys.readouterr().out
    assert "3 stored result(s) of 2 configuration(s)" in out and "recompute-generic-die-1-l50" in out and "recompute-generic-die-1-l60" in out and "dry run" in out
    assert run.calls == [] and sorted(p.name for p in jobs.iterdir()) == ["rows.json"]


def test_apply_without_a_recipe_is_refused(jobs, capsys):
    assert rd.main(["Generic Die 1", "--apply", "--rows-file", rows_file(jobs, ROWS)], Fake()) == 2
    assert "needs --recipe" in capsys.readouterr().err


def test_apply_creates_the_job_folders_and_submits_them_as_background(jobs):
    recipe = jobs / "r.py"
    recipe.write_text("print('recipe')\n", encoding="utf-8")
    run = Fake()
    assert rd.main(["Generic Die 1", "--apply", "--recipe", str(recipe), "--rows-file", rows_file(jobs, ROWS), "--cpus", "2", "--mem", "6"], run) == 0
    assert [c[:3] + c[3:] for c in run.calls] == [["sudo", "motres-agent-job", "submit", "recompute-generic-die-1-l50", "2", "6", "app", "background"],
                                                  ["sudo", "motres-agent-job", "submit", "recompute-generic-die-1-l60", "2", "6", "app", "background"]]
    d = jobs / "recompute-generic-die-1-l60"
    meta = json.loads((d / "job.json").read_text(encoding="utf-8"))
    assert meta["kind"] == "recompute" and meta["die"] == "Generic Die 1" and meta["configuration"] == "L60" and meta["points_total"] == 2 and meta["schema"] == 1
    assert [r["duty"] for r in json.loads((d / "stale.json").read_text(encoding="utf-8"))] == ["peak", "rated"]
    assert (d / "recipe.py").read_text(encoding="utf-8") == "print('recipe')\n"
    assert "recipe.py --die 'Generic Die 1' --config L60 --stale stale.json --out result.json" in (d / "run.sh").read_text(encoding="utf-8")


def test_the_list_is_read_with_the_leased_agent_key_and_refused_without_one(jobs):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"die": "Generic Die 1", "rows": ROWS[:1]}).encode()

    def opener(req, timeout=0):
        seen["url"], seen["auth"] = req.full_url, req.get_header("Authorization")
        return Resp()

    env = {"MOTRES_API": "http://site.test/", "MOTRES_AGENT_KEY": "emk_00000000_secret"}
    assert rd.fetch_rows("Generic Die 1", env, opener) == ROWS[:1]
    assert seen["url"] == "http://site.test/api/takes/recompute?die=Generic%20Die%201" and seen["auth"] == "Bearer emk_00000000_secret"
    with pytest.raises(SystemExit) as e:
        rd.fetch_rows("Generic Die 1", {}, opener)
    assert "agent-account run" in str(e.value) and "emk_" not in str(e.value)


def test_no_address_and_no_key_in_the_source():
    text = (Path(rd.__file__)).read_text(encoding="utf-8")
    assert "@" not in text.replace("@dataclass", "") and "emk_" not in text


def test_the_plan_and_the_dry_run_name_why_each_configuration_is_stale(jobs, capsys):
    rows = [{"config": "L60", "duty": "peak", "kind": "coupled", "reason": "older_sheet", "older_sheet": {}},
            {"config": "L50", "duty": "peak", "kind": "duty result", "reason": "older_build", "stored_build_sig": "x"},
            {"config": "L50", "duty": "rated", "kind": "duty result", "reason": "older_build", "stored_build_sig": "y"}]
    assert [(j["config"], j["reasons"]) for j in rd.plan(rows)] == [("L50", ["older_build"]), ("L60", ["older_sheet"])]
    assert [j["reasons"] for j in rd.plan(ROWS)] == [["older_sheet"], ["older_sheet"]]                  # rows of the old shape read as older_sheet
    run = Fake()
    assert rd.main(["Generic Die 1", "--rows-file", rows_file(jobs, rows)], run) == 0
    out = capsys.readouterr().out
    assert "why: older_build" in out and "why: older_sheet" in out and "3 stored result(s) of 2 configuration(s) are stale" in out
