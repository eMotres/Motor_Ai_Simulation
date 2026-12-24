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
    """The launcher: ``states`` = what it says about a tag, ``fails`` = tags whose submit it refuses."""
    def __init__(self, out="", states=None, fails=()):
        self.calls, self.out, self.states, self.fails = [], out, states or {}, fails

    def __call__(self, cmd):
        self.asks_for_a_password = cmd[1] != "-n"
        cmd = cmd[cmd.index("motres-agent-job") + 1:]
        self.calls.append(cmd)
        if cmd[0] == "status":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps([{"tag": cmd[1], "state": s} for s in self.states.get(cmd[1], [])]), stderr="")
        bad = cmd[0] == "submit" and cmd[1] in self.fails
        return subprocess.CompletedProcess(cmd, int(bad), stdout="" if bad else self.out, stderr="refused" if bad else "")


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
    assert run.calls == [c for t in ("recompute-generic-die-1-l50", "recompute-generic-die-1-l60")
                         for c in (["status", t], ["prep", t], ["submit", t, "2", "6", "app", "background"])]       # prep: the library of today, every time
    assert run.asks_for_a_password is False
    d = jobs / "recompute-generic-die-1-l60"
    meta = json.loads((d / "job.json").read_text(encoding="utf-8"))
    assert meta["kind"] == "recompute" and meta["die"] == "Generic Die 1" and meta["configuration"] == "L60" and meta["points_total"] == 2 and meta["schema"] == 1 and meta["result"] == "result.json"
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


def apply(jobs, run, rows=ROWS, die="Generic Die 1"):
    recipe = jobs / "r.py"
    recipe.write_text("print('recipe')\n", encoding="utf-8")
    return rd.main([die, "--apply", "--recipe", str(recipe), "--rows-file", rows_file(jobs, rows)], run)


@pytest.mark.parametrize("state", ["queued", "launching", "assigned", "running"])
def test_the_folder_of_a_job_that_waits_or_runs_is_not_written_over(jobs, capsys, state):
    d = jobs / "recompute-generic-die-1-l50"
    d.mkdir()
    (d / "recipe.py").write_text("the running one", encoding="utf-8")
    run = Fake(states={d.name: ["finished", state]})
    assert apply(jobs, run) == 1
    assert (d / "recipe.py").read_text(encoding="utf-8") == "the running one" and "NOT queued: L50" in capsys.readouterr().err
    assert ["submit", "recompute-generic-die-1-l60", "4", "12", "app", "background"] in run.calls       # the others go on


def test_one_refusal_does_not_leave_the_rest_unqueued_and_is_named(jobs, capsys):
    run = Fake(fails=("recompute-generic-die-1-l50",))
    assert apply(jobs, run) == 1
    assert [c[1] for c in run.calls if c[0] == "submit"] == ["recompute-generic-die-1-l50", "recompute-generic-die-1-l60"]
    assert "NOT queued: L50" in capsys.readouterr().err


def test_an_older_result_is_not_taken_for_the_new_one(jobs):
    d = jobs / "recompute-generic-die-1-l50"
    d.mkdir()
    (d / "result.json").write_text("old", encoding="utf-8")
    assert apply(jobs, Fake(states={d.name: ["finished"]})) == 0
    assert not (d / "result.json").exists() and (d / "result.json.before").read_text(encoding="utf-8") == "old"


def test_every_job_name_is_one_the_launcher_takes(jobs):
    import re
    long = ["L12 10S-2P round wire 0.71 %d V 85-125" % v for v in (400, 800)]
    tags = [rd.job_tag("Generic Die 1 with a longer name", c) for c in long] + [rd.job_tag("Generic Die 1", "L60")]
    assert len(set(tags)) == 3 and all(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", t) for t in tags) and tags[2] == "recompute-generic-die-1-l60"


def test_two_configurations_never_share_a_folder(jobs, capsys):
    rows = [dict(ROWS[0], config="L60 a"), dict(ROWS[0], config="L60-a"), ROWS[2]]
    run = Fake()
    assert apply(jobs, run, rows) == 1
    assert [c[1] for c in run.calls if c[0] == "submit"] == ["recompute-generic-die-1-l50"] and "two configurations" in capsys.readouterr().err


def test_the_saved_answer_of_the_site_is_a_rows_file(jobs, capsys):
    assert rd.main(["Generic Die 1", "--rows-file", rows_file(jobs, {"die": "Generic Die 1", "rows": ROWS})], Fake()) == 0
    assert "3 stored result(s) of 2 configuration(s)" in capsys.readouterr().out
