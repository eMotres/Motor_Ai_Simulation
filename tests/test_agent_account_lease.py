"""``agent-account`` leases a site account that does NOT hold a take of another session (owner 2026-12-05, reported by US . ferrite: agent1 was leased while it held a
take of another session, and the new session got 409 take_limit).  The lease is tested with the site's list of takes handed in; keys and state are temp files."""
from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def A(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("agent_account", ROOT / "scripts" / "agents" / "agent_account.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    keys = tmp_path / "keys"
    keys.mkdir()
    for a in m.ACCOUNTS:
        (keys / f"{a}.key").write_text("emk_test\n")
    monkeypatch.setattr(m, "KEYDIR", keys)
    monkeypatch.setattr(m, "STATE", tmp_path / "leases.json")
    monkeypatch.setattr(m, "LOCK", tmp_path / "leases.lock")
    monkeypatch.setattr(m, "LOG", tmp_path / "lease_log.tsv")
    return m


def take(acc, die="CIANO28 80 ff3e", cfg="L8-F450-FL", tid="tk_1"):
    return {"id": tid, "holder": f"{acc}@motresres.com", "die": die, "config": cfg}


def lease(A, session, takes, said=None):
    said = [] if said is None else said
    got = A.acquire(session, 600, 4242, takes=takes, say=said.append)
    if got:
        A.release(got)
    return got, said


def test_a_free_account_with_no_open_take_is_leased_first_as_before(A):
    assert lease(A, "s1", [])[0] == "agent1"
    assert lease(A, "s1", [take("agent3")])[0] == "agent1"


def test_an_account_that_holds_a_take_of_another_session_is_skipped_and_the_tool_says_which_and_why(A):
    A._locked(lambda st: st.setdefault("holds", {}).update({"agent1": {"session": "ferrite-A", "takes": ["tk_1"]}}))
    got, said = lease(A, "ferrite-B", [take("agent1")])
    assert got == "agent2"
    assert any("skipped agent1" in s and "CIANO28 80 ff3e / L8-F450-FL" in s and "ferrite-A" in s for s in said)


def test_a_take_nobody_recorded_counts_as_another_sessions(A):
    got, said = lease(A, "s2", [take("agent1"), take("agent2", tid="tk_2")])
    assert got == "agent3" and sum("skipped" in s for s in said) == 2


def test_a_session_gets_back_the_account_that_holds_its_own_take_even_when_another_is_clean(A):
    A._locked(lambda st: st.setdefault("holds", {}).update({"agent2": {"session": "s9", "takes": ["tk_2"]}}))
    assert lease(A, "s9", [take("agent2", tid="tk_2")])[0] == "agent2"


def test_all_accounts_holding_takes_of_others_means_none_is_leased(A):
    takes = [take(a, tid="tk_" + a) for a in A.ACCOUNTS]
    got, said = lease(A, "late", takes)
    assert got is None and len(said) == 4


def test_without_an_answer_from_the_site_the_first_free_account_is_leased_with_a_warning(A):
    got, said = lease(A, "s1", None)
    assert got == "agent1" and any("not readable" in s for s in said)


def test_a_busy_lease_is_still_skipped(A):
    A._locked(lambda st: st.update({"agent1": {"session": "x", "pid": __import__("os").getpid(), "since": time.time(), "until": time.time() + 600}}))
    assert lease(A, "s1", [])[0] == "agent2"


def test_after_the_command_the_open_takes_are_recorded_for_the_session_and_forgotten_when_released(A):
    A.record_holds("agent1", "s1", [take("agent1"), take("agent2", tid="tk_2")])
    st = json.loads(A.STATE.read_text())
    assert st["holds"]["agent1"]["session"] == "s1" and st["holds"]["agent1"]["takes"] == ["tk_1"] and "agent2" not in st["holds"]
    A.record_holds("agent1", "s1", [])
    assert "agent1" not in json.loads(A.STATE.read_text())["holds"]
    A.record_holds("agent1", "s1", None)                      # the site did not answer: the record stays as it is


def test_a_take_whose_own_label_or_purpose_is_the_session_is_this_sessions_even_without_a_record(A):
    """The run that held the account was killed with SIGKILL: nothing was recorded, the site still lists the take."""
    t = take("agent1")
    t["label"] = "US · ferrite"
    assert lease(A, "US · ferrite", [t])[0] == "agent1"
    t2 = take("agent1")
    t2["purpose"] = "us ·  FERRITE"                           # case and blanks do not matter
    assert lease(A, "US · ferrite", [t2])[0] == "agent1"
    got, said = lease(A, "another", [t])
    assert got == "agent2" and any("skipped agent1" in s for s in said)


def test_an_account_with_a_take_of_this_session_and_one_of_another_is_not_this_sessions(A):
    mine = dict(take("agent1"), label="s1")
    other = dict(take("agent1", tid="tk_2"), label="s2")
    assert lease(A, "s1", [mine, other])[0] == "agent2"


def test_sigterm_records_the_open_takes_before_the_run_ends(A, tmp_path):
    """agent-account run, SIGTERM while the command runs: the holds record is written (the child is stopped, exit 143)."""
    import os, signal, subprocess, sys, textwrap
    home = tmp_path / "home"
    (home / ".config/motres/agent_keys").mkdir(parents=True)
    (home / ".config/motres/agent_keys/agent1.key").write_text("emk_test\n")
    runner = tmp_path / "runner.py"
    runner.write_text(textwrap.dedent('''
        import importlib.util, json, sys, time, os
        spec = importlib.util.spec_from_file_location("agent_account", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        m.site_takes = lambda api=None: [{"id": "tk_1", "holder": "agent1@motresres.com", "die": "D", "config": "C", "label": "s-term"}]
        sys.argv = ["agent-account", "run", "--session", "s-term", "--", sys.executable, "-c", "import time; time.sleep(60)"]
        sys.exit(m.main())
    '''))
    script = str(ROOT / "scripts" / "agents" / "agent_account.py")
    p = subprocess.Popen([sys.executable, str(runner), script], env=dict(os.environ, HOME=str(home)), stderr=subprocess.PIPE, text=True)
    assert "running as agent1" in p.stderr.readline()          # printed once the signal handlers are in
    time.sleep(0.3)
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=20) == 128 + signal.SIGTERM
    st = json.loads((home / "jobs/agent_accounts/leases.json").read_text())
    assert st["holds"]["agent1"]["session"] == "s-term" and st["holds"]["agent1"]["takes"] == ["tk_1"] and "agent1" not in {k for k in st if k.startswith("agent") and k != "holds"}


# ── unsaved work left in a workspace (owner 2026-12-06) ────────────────────────────────────────────────────────────────────────────────────────────────────

LEFT = {"die": "Generic Die 1", "config": "L155", "edited": ["air_gap", "tooth_width"]}


def lease_d(A, session, takes, dirty):
    said = []
    got = A.acquire(session, 600, 4242, takes=takes, say=said.append, dirty=dirty)
    if got:
        A.release(got)
    return got, said


def test_an_account_with_a_clean_workspace_is_preferred_to_a_dirty_one(A):
    got, said = lease_d(A, "s1", [], {"agent1": LEFT})
    assert got == "agent2" and not said


def test_a_dirty_account_is_leased_only_when_nothing_clean_is_free_and_the_leftover_is_named(A):
    A._locked(lambda st: st.update({a: {"session": "x", "pid": 1, "since": 0, "until": 9e12} for a in ("agent2", "agent3", "agent4")}))
    A._alive = lambda l: True
    got, said = lease_d(A, "s1", [], {"agent1": LEFT})
    assert got == "agent1"
    assert len(said) == 1 and "Generic Die 1 / L155" in said[0] and "air_gap" in said[0] and "409 unsaved_work" in said[0]


def test_an_unknown_workspace_counts_as_clean(A):
    assert lease_d(A, "s1", [], None)[0] == "agent1"
    assert lease_d(A, "s1", [], {})[0] == "agent1"


def test_the_account_holding_the_sessions_takes_comes_first_even_when_its_workspace_is_dirty(A):
    A._locked(lambda st: st.setdefault("holds", {}).update({"agent3": {"session": "s1", "takes": ["tk_1"]}}))
    t = [take("agent3")]
    assert lease_d(A, "s1", t, {})[0] == "agent3"
    got, said = lease_d(A, "s1", t, {"agent3": LEFT})                            # dirty or not: a take is read by its holder's account only
    assert got == "agent3" and len(said) == 1 and "agent3" in said[0]
    assert lease_d(A, "s1", t, {"agent1": LEFT, "agent2": LEFT})[0] == "agent3"


def test_without_takes_of_its_own_a_clean_account_goes_before_a_dirty_one_and_the_dirty_one_is_last(A):
    t = [take("agent3", tid="tk_x")]                                               # another session's take: agent3 is skipped
    A._locked(lambda st: st.setdefault("holds", {}).update({"agent3": {"session": "other", "takes": ["tk_x"]}}))
    assert lease_d(A, "s1", t, {"agent1": LEFT})[0] == "agent2"


def test_leftovers_ask_each_account_with_its_own_key_and_skip_clean_and_silent_ones(A, monkeypatch):
    import io, urllib.request
    seen = []

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=0):
        seen.append(req.get_header("Authorization"))
        if len(seen) == 1:
            return R(b'{"unsaved": true, "context": {"die": "D", "config": "C"}, "edited": ["air_gap"]}')
        if len(seen) == 2:
            return R(b'{"unsaved": false, "context": null, "edited": []}')
        raise OSError("down")
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    got = A.workspace_leftovers(api="http://x")
    assert got == {"agent1": {"die": "D", "config": "C", "edited": ["air_gap"]}}
    assert len(seen) == 4


# ── read-only leases (2026-12-21): GET-only work is not blocked by other sessions' takes ───────────────────────────────────────────────────────────────────

def lease_ro(A, session, takes, dirty=None):
    got = A.acquire(session, 600, 4242, takes=takes, say=lambda m: None, dirty=dirty, read_only=True)
    if got:
        A.release(got)
    return got


def test_read_only_leases_an_account_that_holds_takes_of_other_sessions(A):
    """Every account holds another session's parked take: a normal lease gets nothing, a read-only lease still gets one."""
    takes = [take(a, tid="tk_%s" % a) for a in A.ACCOUNTS]
    assert lease(A, "writer", takes)[0] is None
    assert lease_ro(A, "watcher", takes) == "agent1"


def test_read_only_prefers_the_accounts_a_writer_cannot_use(A):
    assert lease_ro(A, "watcher", [take("agent3")]) == "agent3"                           # open takes of another session first
    assert lease_ro(A, "watcher", [], dirty={"agent2": LEFT}) == "agent2"                # then a dirty workspace
    assert lease_ro(A, "watcher", []) == "agent1"                                        # then a clean one
    assert lease_ro(A, "watcher", None) == "agent4"                                      # takes unknown: the last free one


def test_read_only_never_leases_a_busy_account_and_marks_its_own_lease(A):
    import os
    for a in A.ACCOUNTS[:3]:
        A._locked(lambda st, a=a: st.update({a: {"session": "x", "pid": os.getpid(), "since": time.time(), "until": time.time() + 600}}))
    got = A.acquire("watcher", 600, os.getpid(), takes=[take("agent1")], read_only=True)
    assert got == "agent4" and json.loads(A.STATE.read_text())["agent4"]["read_only"] is True
    assert A.acquire("watcher2", 600, os.getpid(), takes=[], read_only=True) is None    # all four busy (one of them read-only)
    assert lease(A, "writer", [])[0] is None                                             # a read-only lease is busy for a writer too


def test_api_helper_refuses_a_non_get_under_a_read_only_lease_before_sending(A):
    sent = []
    env = {"MOTRES_API": "http://x", "MOTRES_AGENT_KEY": "emk_test", "MOTRES_AGENT_READONLY": "1"}
    for m in ("POST", "put", "DELETE", "PATCH"):
        with pytest.raises(PermissionError):
            A.api_get("/api/take", m, env=env, opener=lambda *a, **k: sent.append(a))
    assert sent == []

    import io

    class R(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
    seen = []
    assert A.api_get("api/threads", env=env, opener=lambda req, timeout=0: (seen.append((req.get_method(), req.full_url)), R(b"{}"))[1]) == (200, "{}")
    assert seen == [("GET", "http://x/api/threads")]
    del env["MOTRES_AGENT_READONLY"]
    A.api_get("api/take", "POST", env=env, opener=lambda req, timeout=0: (seen.append(req.get_method()), R(b"{}"))[1])
    assert seen[-1] == "POST"                                                            # a normal lease is unchanged


def test_a_read_only_run_gets_the_flag_and_records_no_holds(A, tmp_path):
    import os, subprocess, sys, textwrap
    home = tmp_path / "home"
    (home / ".config/motres/agent_keys").mkdir(parents=True)
    (home / ".config/motres/agent_keys/agent1.key").write_text("emk_test\n")
    (home / "jobs/agent_accounts").mkdir(parents=True)
    held = {"holds": {"agent1": {"session": "parked", "takes": ["tk_1"], "at": 1.0}}}
    (home / "jobs/agent_accounts/leases.json").write_text(json.dumps(held))
    out = tmp_path / "flag.txt"
    runner = tmp_path / "runner.py"
    runner.write_text(textwrap.dedent('''
        import importlib.util, sys
        spec = importlib.util.spec_from_file_location("agent_account", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        m.site_takes = lambda api=None: [{"id": "tk_1", "holder": "agent1@motresres.com", "die": "D", "config": "C", "label": "parked"}]
        m.workspace_leftovers = lambda api=None, accounts=None: {}
        sys.argv = ["agent-account", "run", "--read-only", "--session", "watcher", "--wait-min", "0", "--",
                    sys.executable, "-c", "import os; open(%r, 'w').write(os.environ.get('MOTRES_AGENT_READONLY', '-'))"]
        sys.exit(m.main())
    ''' % str(out)))
    script = str(ROOT / "scripts" / "agents" / "agent_account.py")
    p = subprocess.run([sys.executable, str(runner), script], env=dict(os.environ, HOME=str(home)), capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert "running as agent1@motresres.com (read-only)" in p.stderr
    assert out.read_text() == "1"
    st = json.loads((home / "jobs/agent_accounts/leases.json").read_text())
    assert st["holds"] == held["holds"] and "agent1" not in st                            # holds untouched, lease released
