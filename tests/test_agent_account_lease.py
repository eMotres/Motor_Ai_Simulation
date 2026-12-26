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
    assert got is None and len(said) == len(A.ACCOUNTS)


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
        m.site_takes = lambda api=None, fresh=False: [{"id": "tk_1", "holder": "agent1@motresres.com", "die": "D", "config": "C", "label": "s-term"}]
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
    A._locked(lambda st: st.update({a: {"session": "x", "pid": 1, "since": 0, "until": 9e12} for a in A.ACCOUNTS[1:]}))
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
    assert len(seen) == len(A.ACCOUNTS)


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
    assert lease_ro(A, "watcher", None) == A.ACCOUNTS[-1]                                 # takes unknown: the last free one


def test_read_only_never_leases_a_busy_account_and_marks_its_own_lease(A):
    import os
    for a in A.ACCOUNTS[:-1]:
        A._locked(lambda st, a=a: st.update({a: {"session": "x", "pid": os.getpid(), "since": time.time(), "until": time.time() + 600}}))
    got = A.acquire("watcher", 600, os.getpid(), takes=[take("agent1")], read_only=True)
    assert got == A.ACCOUNTS[-1] and json.loads(A.STATE.read_text())[got]["read_only"] is True
    assert A.acquire("watcher2", 600, os.getpid(), takes=[], read_only=True) is None    # all busy (one of them read-only)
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
        m.site_takes = lambda api=None, fresh=False: [{"id": "tk_1", "holder": "agent1@motresres.com", "die": "D", "config": "C", "label": "parked"}]
        m.workspace_leftovers = lambda api=None, accounts=None, ask=True: {}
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


# ── production leases (2026-12-22): order / BOM / price writes are not blocked by parked takes, and nothing else passes ─────────────────────────────────────

P = "/api/production/CIANO28%2080/L8-F450/"
M3 = "/api/projects/prj_1/model3d"
S3 = "/api/projects/prj_1/schemas"
D3 = "/api/projects/prj_1/documents"


def test_production_leases_an_account_with_parked_takes_but_never_a_busy_one(A):
    import os
    takes = [take(a, tid="tk_%s" % a) for a in A.ACCOUNTS]
    assert lease(A, "writer", takes)[0] is None
    assert A.acquire("orders", 600, os.getpid(), takes=takes, production=True) == "agent1"
    assert json.loads(A.STATE.read_text())["agent1"]["production"] is True
    for a in A.ACCOUNTS[1:]:
        A._locked(lambda st, a=a: st.update({a: {"session": "x", "pid": os.getpid(), "since": time.time(), "until": time.time() + 600}}))
    assert A.acquire("orders2", 600, os.getpid(), takes=takes, production=True) is None


@pytest.mark.parametrize("method,path", [
    ("POST", P + "parts"), ("PATCH", P + "parts/p1"), ("PUT", P + "bom"), ("PUT", P + "bom?list=tooling"), ("PUT", P + "costs"), ("POST", P + "order"),
    ("PATCH", P + "orders/o1"), ("POST", P + "orders/o1/placed"), ("PUT", P + "orders/o1/prices"), ("PATCH", P + "order-quantity"), ("POST", P + "shop-orders"),
    ("GET", P + "documents"), ("GET", "/api/production"), ("GET", "/api/orders?status=draft")])
def test_production_gate_lets_parts_bom_orders_and_prices_through(A, method, path):
    assert A.production_refusal(method, path) is None


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/take"), ("DELETE", "/api/take/tk_1"), ("PUT", "/api/family/config"), ("PATCH", "/api/family/die/D"), ("PATCH", "/api/simulation/config"),
    ("POST", "/api/coupled/run"), ("PUT", "/api/admin/production/D/C/members"), ("POST", "/api/production"), ("PUT", P + "spec_config"),
    ("PUT", P + "members/a@b.c/rights"), ("POST", P + "revisions"), ("POST", P + "threads"), ("POST", P + "order/suppliers"), ("POST", P + "orders/o1/send"),
    ("POST", P + "orders/o1/place"), ("POST", P + "orders/o1/%73end"), ("GET", "/api/family/dies"), ("OPTIONS", P + "bom"),
    ("POST", "/api/production/D/C/bom/../../../../take"), ("POST", "/api/production/D/C/bom/%2e%2e/spec_config"), ("PUT", "/api/production/D/C%2Fspec_config/bom"),
    ("POST", "/api/production//C/bom/x"), ("PUT", P + "bom/"), ("POST", "http://x" + P + "bom"), ("POST", "//x" + P + "bom")])
def test_production_gate_refuses_takes_dies_configurations_mail_and_disguised_paths(A, method, path):
    assert A.production_refusal(method, path)


def test_production_gate_refuses_a_take_id_even_on_an_allowed_write(A):
    assert "take" in A.production_refusal("PUT", P + "bom", {"x-take-id": "tk_1"})


def test_every_write_the_gate_allows_is_a_production_route_that_reads_no_machine_and_no_take(A):
    """The reason such a write may use an account with parked takes.  A production module that starts to read the loaded machine or a take must be judged again."""
    import re
    src = ROOT / "src" / "motor_ai_sim" / "production"
    text = "\n".join(f.read_text(encoding="utf-8") for f in src.glob("*.py"))
    served = {m.split("/")[0] for m in re.findall(r'@router\.(?:post|put|patch|delete)\("/\{die\}/\{config\}/([^"]+)"', text)}
    assert A.PRODUCTION_WRITES <= served
    assert not re.search(r"_require_die_write|take_of_request|motor_ai_sim import takes|get_motor_config|load_config\(|config_file\(\)|_active_ctx|/family/activate", text)


@pytest.mark.parametrize("method,path", [
    ("POST", P + "documents"), ("POST", P + "documents/d1/archive"), ("GET", P + "documents"), ("GET", P + "files/f1"),
    ("GET", M3), ("GET", M3 + "?archived=1"), ("GET", M3 + "/m1/model.glb"), ("POST", M3), ("PATCH", M3 + "/m1"),
    ("GET", D3), ("GET", D3 + "?archived=1"), ("POST", D3), ("GET", S3), ("GET", S3 + "/main"), ("GET", S3 + "/main/versions/2"), ("PUT", S3 + "/main")])
def test_production_gate_lets_a_document_and_the_project_model_through(A, method, path):
    assert A.production_refusal(method, path) is None
    assert "take" in A.production_refusal(method, path, {"X-Take-Id": "tk_1"})


@pytest.mark.parametrize("method,path", [
    ("PUT", P + "documents/d1/public"), ("DELETE", P + "documents/d1/public"), ("POST", P + "documents/d1/public"),
    ("DELETE", P + "documents"), ("DELETE", P + "documents/d1"), ("DELETE", P + "documents/d1/archive"), ("PATCH", P + "documents/d1"), ("PUT", P + "documents"),
    ("POST", P + "documents/archive-replaced"), ("POST", P + "documents/d1"), ("POST", P + "documents/d1/send"), ("POST", P + "documents/d1/archive/x"),
    ("POST", P + "documents/d1%2Farchive"), ("POST", P + "documents/../spec_config"), ("PUT", P + "files/f1/share"), ("POST", P + "revisions"),
    ("POST", P + "revisions/r1/publish"), ("DELETE", M3), ("DELETE", M3 + "/m1"), ("PUT", M3), ("PATCH", M3), ("POST", M3 + "/m1"), ("PATCH", M3 + "/m1/x"),
    ("GET", M3 + "/m1/download"), ("POST", M3 + "/../members"), ("GET", "/api/projects"), ("GET", "/api/projects/prj_1"), ("PATCH", "/api/projects/prj_1"),
    ("GET", "/api/projects/prj_1/spec"), ("PUT", "/api/projects/prj_1/spec"), ("POST", "/api/projects/prj_1/members"), ("POST", "/api/projects/prj_1/messages"),
    ("DELETE", D3), ("DELETE", D3 + "/d1"), ("PATCH", D3), ("PATCH", D3 + "/d1"), ("PUT", D3), ("POST", D3 + "/d1"), ("PUT", D3 + "/release"), ("GET", D3 + "/d1/download"),
    ("POST", S3), ("PUT", S3), ("PATCH", S3 + "/main"), ("DELETE", S3 + "/main"), ("POST", S3 + "/main"), ("PUT", S3 + "/main/versions/2"), ("PUT", S3 + "/a%2Fb"),
    ("GET", D3 + ".zip"), ("POST", D3 + "/d1%2Farchive"), ("GET", "/api/projects/prj_1/prices"), ("POST", "/api/admin/projects/prj_1/model3d")])
def test_production_gate_refuses_delete_and_the_neighbours_of_the_upload_routes(A, method, path):
    assert A.production_refusal(method, path)


def test_every_upload_route_the_gate_allows_is_served_and_the_project_model_reads_no_machine_and_no_take(A):
    import re
    model = (ROOT / "src/motor_ai_sim/development/project_model3d.py").read_text(encoding="utf-8")
    docs = (ROOT / "src/motor_ai_sim/development/documents.py").read_text(encoding="utf-8")
    schemas = (ROOT / "src/motor_ai_sim/development/project_schema_routes.py").read_text(encoding="utf-8")
    drawing = "".join((ROOT / "src/motor_ai_sim/development" / f).read_text(encoding="utf-8") for f in ("project_schema.py", "project_schema_facts.py"))
    served = set()
    for prefix, text in (("/api/production", (ROOT / "src/motor_ai_sim/production/routes.py").read_text(encoding="utf-8")), ("/api/projects", model), ("/api/projects", docs), ("/api/projects", schemas)):
        served |= {(m.upper(), prefix + re.sub(r"\{[^}]+\}", "*", p)) for m, p in re.findall(r'@router\.(\w+)\("([^"]+)"', text)}
    assert A.PRODUCTION_ROUTES <= served
    assert not re.search(r"_require_die_write|take_of_request|motor_ai_sim import takes|get_motor_config|load_config\(|config_file\(\)|_active_ctx|/family/activate", model + docs + schemas + drawing)


# ── the documents of a project (2026-12-23): only internal ones, judged on the form itself ──────────────────────────────────────────────────────────────────
MP = "multipart/form-data; boundary=b0"


def part(name, value, filename=None, extra=""):
    return ('Content-Disposition: form-data; name="%s"%s%s\r\n\r\n' % (name, '; filename="%s"' % filename if filename else "", extra)).encode() + value


def form(*parts):
    return b"".join(b"--b0\r\n" + p + b"\r\n" for p in parts) + b"--b0--\r\n"


FILE = part("file", b"%PDF-1.7\r\n--b\r\n\x00\xff", "drawing v2.pdf", "\r\nContent-Type: application/pdf")
YES = part("internal", b"true")


@pytest.mark.parametrize("ctype,body", [
    (MP, form(FILE, YES)), (MP, form(YES, FILE)), (MP, form(YES, FILE)[:-2]), ('multipart/form-data; boundary="b0"', form(YES, FILE)), (MP, form(part("internal", b"True"), FILE)),
    (MP, form(YES, part("folder", b"docs"), part("revision", b"R2"), FILE)), (MP, form(YES, part("file", b"x", "\u56fe.pdf")))])
def test_an_internal_document_of_a_project_passes(A, ctype, body):
    assert A.internal_upload_refusal(ctype, body) is None


@pytest.mark.parametrize("ctype,body,why", [
    (MP, form(FILE), "internal=true"), (MP, form(FILE, part("internal", b"false")), "internal=true"),
    *[(MP, form(FILE, part("internal", v)), "internal=true") for v in (b"", b"0", b"1", b"yes", b"on", b"\"true\"", b" true", b"true\r\n", b"truee", "\u0442rue".encode())],
    *[(MP, form(FILE, part(n, b"true")), "only, not") for n in ("Internal", "INTERNAL", "internal ", "internal[]", "is_internal", "intern\u0430l")],
    (MP, form(FILE, YES, YES), "twice"), (MP, form(FILE, YES, part("internal", b"false")), "twice"), (MP, form(FILE, part("internal", b"false"), YES), "twice"),
    (MP, form(FILE, FILE, YES), "twice"), (MP, form(FILE, part("internal", b"true", "x.txt")), "reads it"), (MP, form(part("file", b"text"), YES), "reads it"),
    *[(MP, form(FILE, YES, part("price_restricted", v)), "prices") for v in (b"true", b"false", b"")],
    (MP, form(FILE, YES, part("archived", b"false")), "only, not"), (MP, form(YES), "no file"),
    (None, form(FILE, YES), "multipart"), ("application/json", b'{"internal": true}', "multipart"), ("application/x-www-form-urlencoded", b"internal=true", "multipart"),
    (MP + "; charset=utf-16", form(FILE, YES), "multipart"), (MP + "; boundary=b1", form(FILE, YES), "multipart"), ("multipart/mixed; boundary=b0", form(FILE, YES), "multipart"),
    (MP, None, "readable"), (MP, b"", "readable"), (MP, b"internal=true", "readable"), ("multipart/form-data; boundary=b1", form(FILE, YES), "readable"),
    (MP, form(FILE, YES)[:-6], "readable"), (MP, b"x\r\n" + form(FILE, YES), "readable"), (MP, form(FILE, YES) + form(part("internal", b"false")), "readable"),
    (MP, form(FILE, YES).replace(b"\r\n", b"\n"), "readable"), (MP, form(FILE, YES).replace(b"--b0--", b"--b0x"), "readable"),
    (MP, form(part("file", b"x\r\n--b0 \r\n", "a.pdf"), YES), "readable"),
    (MP, form(FILE, part("internal", b"true", extra="\r\nContent-Disposition: form-data; name=\"x\"")), "readable"),
    (MP, form(FILE, part("internal", b"true", extra="; name=\"x\"")), "readable"), (MP, form(FILE, part("internal", b"true", extra="\r\nContent-Transfer-Encoding: base64")), "readable")])
def test_a_project_document_that_is_not_plainly_internal_is_refused(A, ctype, body, why):
    assert why in A.internal_upload_refusal(ctype, body)


def test_the_site_reads_an_accepted_form_as_internal(A):
    """The same bytes through the site's own form parser and its own reading of the flag."""
    import asyncio
    from starlette.requests import Request
    from motor_ai_sim.development.documents import _flag
    body = form(part("internal", b"True"), part("revision", b"R2"), FILE)
    assert A.internal_upload_refusal(MP, body) is None

    async def read():
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}
        got = await Request({"type": "http", "method": "POST", "headers": [(b"content-type", MP.encode())]}, receive).form()
        return _flag(got.get("internal")), got["file"].filename, await got["file"].read(), sorted(got)
    assert asyncio.run(read()) == (True, "drawing v2.pdf", b"%PDF-1.7\r\n--b\r\n\x00\xff", ["file", "internal", "revision"])


@pytest.mark.parametrize("staff", [True, False, None])
def test_the_gate_uploads_a_project_document_only_where_the_site_keeps_it_internal(A, staff):
    import threading, urllib.error, urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def go(self):
            seen.append((self.command, self.path, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            data = json.dumps({"is_staff": staff}).encode()
            self.send_response(200 if staff is not None else 404); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        do_GET = do_POST = go
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with A.production_gate("http://127.0.0.1:%d" % srv.server_address[1], "emk_secret") as (at, token):
            def post(body):
                req = urllib.request.Request(at + D3, method="POST", data=body, headers={"Authorization": "Bearer " + token, "Content-Type": MP})
                try:
                    with urllib.request.urlopen(req, timeout=20) as r:
                        return r.status, ""
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read())["detail"]["message"]
            assert post(form(FILE))[0] == 403 and seen == []                              # a refused form: nothing goes to the site
            good = form(YES, FILE)
            if staff:
                assert post(good)[0] == 200 and post(good)[0] == 200
                assert seen == [("GET", D3, b""), ("POST", D3, good), ("POST", D3, good)]   # asked once; the file arrives byte for byte
            else:
                code, said = post(good)
                assert code == 403 and "internal" in said and seen == [("GET", D3, b"")]
    finally:
        srv.shutdown(); srv.server_close()


# ── the diagrams of a project (2026-12-26): only internal ones, and never one that a customer reads already ──────────────────────────────

@pytest.mark.parametrize("body,passes", [
    (b'{"revision": 0, "internal": true, "diagram": {}}', True), (b'{"internal": true, "document": "d1"}', True),
    *[(b, False) for b in (None, b"", b"{}", b"[]", b"true", b'[{"internal": true}]', b'{"diagram": {"internal": true}}', b'{"Internal": true}', b'{"internal": 1}', b'{"internal": "true"}',
                           b'{"internal": false}', b'{"internal": null}', b'{"internal": true, "internal": false}', b'{"internal": false, "internal": true}',
                           b'{"internal": true} x', b"[" * 200000)]])
def test_a_diagram_is_saved_plainly_internal(A, body, passes):
    assert (A.internal_diagram_refusal(body) is None) is passes


@pytest.mark.parametrize("listed,why", [
    ({"staff": True, "schemas": []}, None),
    ({"staff": True, "schemas": [{"id": "main", "automatic": True}]}, None),
    ({"staff": True, "schemas": [{"id": "main", "automatic": False, "internal": True}]}, None),
    ({"staff": True, "schemas": [{"id": "wiring", "automatic": False}]}, None),
    ({"staff": True, "schemas": [{"id": "main", "automatic": False}]}, "open to everybody"),
    ({"staff": False, "schemas": []}, "internal"), ({"schemas": []}, "internal"), ({"staff": True}, "did not say"), (None, "did not say")])
def test_the_gate_saves_a_diagram_only_where_no_customer_reads_it(A, listed, why):
    import threading, urllib.error, urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def go(self):
            seen.append((self.command, self.path, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            data = json.dumps(listed).encode()
            self.send_response(200 if listed is not None else 404); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        do_GET = do_PUT = go
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with A.production_gate("http://127.0.0.1:%d" % srv.server_address[1], "emk_secret") as (at, token):
            def put(body):
                req = urllib.request.Request(at + S3 + "/main", method="PUT", data=body, headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=20) as r:
                        return r.status, ""
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read())["detail"]["message"]
            assert put(b'{"revision": 0}')[0] == 403 and seen == []
            good = b'{"revision": 0, "internal": true}'
            code, said = put(good)
            if why is None:
                assert code == 200 and seen == [("GET", S3, b""), ("PUT", S3 + "/main", good)]
            else:
                assert code == 403 and why in said and seen == [("GET", S3, b"")]
    finally:
        srv.shutdown(); srv.server_close()


@pytest.fixture()
def site():
    """A stand-in for the site: records what arrives, answers 200 (404 for ``missing``, a redirect for ``moved``)."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def go(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, self.path, body, dict(self.headers)))
            self.send_response(404 if "missing" in self.path else 307 if "moved" in self.path else 200)
            if "moved" in self.path:
                self.send_header("Location", "/api/take")
            self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
        do_GET = do_POST = do_PUT = go
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_address[1], seen
    srv.shutdown(); srv.server_close()


def test_the_gate_forwards_with_the_site_key_and_stops_the_rest_before_the_site(A, site):
    import urllib.error, urllib.request
    api, seen = site

    def call(at, method, path, token, body=None, **head):
        req = urllib.request.Request(at + path, method=method, data=body, headers={"Authorization": "Bearer " + token, **head})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    with A.production_gate(api, "emk_secret") as (at, token):
        assert "emk_" not in token
        assert call(at, "PUT", P + "bom?list=tooling", token, b'{"rows": []}', **{"Content-Type": "application/json", "X-Other": "1"}) == (200, b"{}")
        method, path, body, head = seen.pop()
        assert (method, path, body) == ("PUT", P + "bom?list=tooling", b'{"rows": []}')
        assert head["Authorization"] == "Bearer emk_secret" and head["Content-Type"] == "application/json" and "X-Other" not in head
        step = b"--b\r\n\r\nISO-10303-21;\x00\xff\r\n--b--\r\n" * 4000                       # an upload arrives byte for byte with its boundary
        assert call(at, "POST", M3, token, step, **{"Content-Type": "multipart/form-data; boundary=b"})[0] == 200
        method, path, body, head = seen.pop()
        assert (method, path, body, head["Content-Type"]) == ("POST", M3, step, "multipart/form-data; boundary=b")
        for m, path in (("DELETE", P + "documents/d1"), ("PUT", P + "files/f1/share"), ("DELETE", M3 + "/m1"), ("POST", "/api/projects/prj_1/members")):
            assert call(at, m, path, token, b"{}")[0] == 403
        assert call(at, "POST", M3, token, step, **{"X-Take-Id": "tk_1"})[0] == 403
        code, body = call(at, "POST", "/api/take", token, b"{}")
        assert code == 403 and json.loads(body)["detail"]["code"] == "production_lease"
        assert call(at, "PUT", P + "bom", token, b"{}", **{"X-Take-Id": "tk_1"})[0] == 403
        assert call(at, "PUT", P + "bom", "emk_secret", b"{}")[0] == 401
        assert seen == []                                                                # none of the refused ones reached the site
        assert call(at, "GET", P + "parts/missing", token)[0] == 404                      # the site's own answer comes back
        seen.clear()
        assert call(at, "PUT", P + "bom/moved", token, b"{}")[0] == 307 and len(seen) == 1   # a redirect is not followed with the key
    with pytest.raises(OSError):
        urllib.request.urlopen(at + "/api/production", timeout=5)                        # closed with the lease


def test_a_production_run_never_sees_the_site_key_and_leaves_the_holds(A, tmp_path, site):
    import os, subprocess, sys, textwrap
    api, seen = site
    home = tmp_path / "home"
    (home / ".config/motres/agent_keys").mkdir(parents=True)
    (home / ".config/motres/agent_keys/agent1.key").write_text("emk_test\n")
    (home / "jobs/agent_accounts").mkdir(parents=True)
    held = {"agent1": {"session": "parked", "takes": ["tk_1"], "at": 1.0}}
    (home / "jobs/agent_accounts/leases.json").write_text(json.dumps({"holds": held}))
    script = str(ROOT / "scripts" / "agents" / "agent_account.py")
    out = tmp_path / "env.json"
    inner = tmp_path / "inner.py"
    inner.write_text(textwrap.dedent('''
        import json, os, subprocess, sys
        api = [sys.executable, sys.argv[1], "api", "--method", "POST", "--json", "{}"]
        codes = [subprocess.run(api + [p]).returncode for p in ("/api/production/D/C/order", "/api/take")]
        json.dump({"env": dict(os.environ), "codes": codes}, open(sys.argv[2], "w"))
    '''))
    runner = tmp_path / "runner.py"
    runner.write_text(textwrap.dedent('''
        import importlib.util, sys
        spec = importlib.util.spec_from_file_location("agent_account", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        m.site_takes = lambda api=None, fresh=False: [{"id": "tk_1", "holder": "agent1@motresres.com", "die": "D", "config": "C", "label": "parked"}]
        m.workspace_leftovers = lambda api=None, accounts=None, ask=True: {}
        sys.argv = ["agent-account", "run", "--production", "--session", "orders", "--wait-min", "0", "--", sys.executable, sys.argv[2], sys.argv[1], sys.argv[3]]
        sys.exit(m.main())
    '''))
    p = subprocess.run([sys.executable, str(runner), script, str(inner), str(out)], env=dict(os.environ, HOME=str(home), MOTRES_API=api),
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert "(production writes only)" in p.stderr and "refused under a --production lease" in p.stderr
    got = json.loads(out.read_text())
    assert got["codes"] == [0, 1] and [(m, path) for m, path, _b, _h in seen] == [("POST", "/api/production/D/C/order")]
    assert "emk_test" not in json.dumps(got["env"]) and got["env"]["MOTRES_API"].startswith("http://127.0.0.1:")
    st = json.loads((home / "jobs/agent_accounts/leases.json").read_text())
    assert st["holds"] == held and "agent1" not in st


# ── one revision with an explicit key (2026-12-23) ─────────────────────────────────────────────────────────────────────────────────────────────────────────

WHO = ("CIANO28 80", "L8-F450")


@pytest.mark.parametrize("method,path", [("POST", P + "revisions/preview"), ("POST", P + "revisions"), ("PUT", P + "files/f1/share")])
def test_a_revision_is_open_only_with_the_key_and_only_for_the_named_production(A, method, path):
    assert A.production_refusal(method, path)                                              # plain --production
    assert A.production_refusal(method, path, {}, WHO) is None
    assert "take" in A.production_refusal(method, path, {"X-Take-Id": "tk_1"}, WHO)
    for other in (("CIANO28 80", "L8-F451"), ("CIANO28", "L8-F450"), ("L8-F450", "CIANO28 80")):
        assert "/".join(other) in A.production_refusal(method, path, {}, other)


@pytest.mark.parametrize("method,path", [
    ("POST", P + "revisions/1.2/ack"), ("POST", P + "revisions/1.2"), ("POST", P + "revisions/1.2/publish"), ("POST", P + "revisions/1.2/resend"), ("PUT", P + "revisions"),
    ("PATCH", P + "revisions/1.2"), ("DELETE", P + "revisions/1.2"), ("DELETE", P + "revisions"), ("POST", P + "revisions/preview/x"), ("POST", P + "revisions%2Fpreview"),
    ("POST", P + "members"), ("POST", P + "orders/o1/send"), ("POST", "/api/take"),
    ("POST", P + "files/f1/share"), ("DELETE", P + "files/f1/share"), ("PUT", P + "files/f1"), ("PUT", P + "files/share"), ("PUT", P + "files/f1/share/x"),
    ("PUT", P + "files/f1%2Fshare"), ("PUT", "/api/projects/prj_1/files/f1/share")])
def test_the_key_opens_nothing_else(A, method, path):
    assert A.production_refusal(method, path, {}, WHO)


def test_the_revision_routes_the_key_knows_are_all_there_are(A):
    """A new revision route must be judged here: only the preview and the publication are open."""
    import re
    text = (ROOT / "src/motor_ai_sim/production/routes.py").read_text(encoding="utf-8")
    assert set(re.findall(r'@router\.(\w+)\("/\{die\}/\{config\}/(revisions[^"]*)"', text)) == {
        ("get", "revisions"), ("post", "revisions/preview"), ("post", "revisions"), ("post", "revisions/{rev_number}/ack")}


@pytest.fixture()
def revisions():
    """A stand-in for the site that answers a publication with the codes of ``plan`` in turn ("drop" = the connection ends without an answer), then 200."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen, plan = [], []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append(self.path)
            code = plan.pop(0) if plan and self.path.endswith("/revisions") else 200
            if code == "drop":
                self.close_connection = True
                return
            self.send_response(code); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_address[1], seen, plan
    srv.shutdown(); srv.server_close()


@pytest.mark.parametrize("answers,codes,notes", [
    ([200], [200, 403, 403], [200]), ([201], [201, 403, 403], [201]),
    ([422, 200], [422, 200, 403], [422, 200]),                                            # the site refused: nothing was published, it does not count
    ([500], [500, 403, 403], [500]), (["drop"], [502, 403, 403], ["no answer"])])         # it may have been published: it counts
def test_one_publication_per_lease_and_any_number_of_previews(A, revisions, answers, codes, notes):
    import urllib.error, urllib.request
    api, seen, plan = revisions
    plan += answers
    said = []

    def post(at, path, token):
        try:
            with urllib.request.urlopen(urllib.request.Request(at + path, method="POST", data=b"{}", headers={"Authorization": "Bearer " + token}), timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
    with A.production_gate(api, "emk_secret", WHO, said.append) as (at, token):
        assert [post(at, P + "revisions/preview", token) for _ in range(3)] == [200, 200, 200]
        assert [post(at, P + "revisions", token) for _ in range(3)] == codes
        assert said == notes and len([p for p in seen if p.endswith("/revisions")]) == len(notes)     # a refused one never reached the site
        assert post(at, P + "revisions/preview", token) == 200
        assert post(at, "/api/production/OTHER/L8-F450/revisions", token) == 403
    with A.production_gate(api, "emk_secret") as (at, token):
        assert post(at, P + "revisions/preview", token) == 403 and post(at, P + "revisions", token) == 403


def test_the_key_needs_production_and_one_whole_name(A, monkeypatch, capsys):
    import sys
    for argv in (["--publish-revision", "D/C"], ["--read-only", "--publish-revision", "D/C"], ["--production", "--publish-revision", "D"],
                 ["--production", "--publish-revision", "D/C/x"], ["--production", "--publish-revision", "/C"]):
        monkeypatch.setattr(sys, "argv", ["agent-account", "run", *argv, "--", "true"])
        with pytest.raises(SystemExit) as e:
            A.main()
        assert e.value.code == 2
    assert "only with --production" in capsys.readouterr().err
    assert not A.LOG.exists() and not A.STATE.exists()                                      # nothing was leased


def test_the_log_names_the_session_and_the_production(A, monkeypatch, revisions):
    import sys
    api, seen, _plan = revisions
    monkeypatch.setenv("MOTRES_API", api)
    monkeypatch.setattr(A, "site_takes", lambda *a, **k: [])
    monkeypatch.setattr(A, "workspace_leftovers", lambda *a, **k: {})
    call = ("import os, urllib.request as u; u.urlopen(u.Request(os.environ['MOTRES_API'] + '%s', method='POST', data=b'{}', "
            "headers={'Authorization': 'Bearer ' + os.environ['MOTRES_AGENT_KEY']}))" % (P + "revisions"))
    monkeypatch.setattr(sys, "argv", ["agent-account", "run", "--production", "--publish-revision", "/".join(WHO), "--session", "writer", "--wait-min", "0", "--",
                                      sys.executable, "-c", call])
    assert A.main() == 0
    rows = [x.split("\t")[1:] for x in A.LOG.read_text().splitlines()]
    assert ["lease-publish-revision", "agent1", "writer", "CIANO28 80/L8-F450"] in rows and ["publish-revision", "agent1", "writer", "CIANO28 80/L8-F450", "200"] in rows
    assert seen == [P + "revisions"] and "emk_" not in A.LOG.read_text()


# ── the site's daily limit (2026-12-23): the answers are shared for 5 minutes and a 429 is waited out ──────────────────────────────────────────────────────

@pytest.fixture()
def quota_site(A, monkeypatch):
    """A site that counts its requests: ``seen`` = [(path, key)], ``limited`` = keys answered 429, ``now`` = the clock."""
    import io, types, urllib.error, urllib.request
    for a in A.ACCOUNTS:
        (A.KEYDIR / f"{a}.key").write_text(f"emk_{a}\n")
    s = types.SimpleNamespace(seen=[], limited={}, now=1000.0, takes=[], unsaved=False)

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=0):
        path, key = req.full_url.replace("http://x", ""), req.get_header("Authorization").split("emk_")[1]
        s.seen.append((path, key))
        if key in s.limited:
            raise urllib.error.HTTPError(req.full_url, 429, "limit", s.limited[key], None)
        return R(json.dumps({"takes": s.takes} if path == "/api/takes" else
                            {"unsaved": s.unsaved, "context": {"die": "D", "config": "C"}, "edited": ["air_gap"]}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(A.time, "time", lambda: s.now)
    monkeypatch.setenv("MOTRES_API", "http://x")
    return s


def test_the_answers_are_asked_once_in_five_minutes(A, quota_site):
    quota_site.takes = [take("agent1")]
    for _ in range(5):
        assert A.site_takes() == quota_site.takes and A.workspace_leftovers() == {}
    assert len(quota_site.seen) == 1 + len(A.ACCOUNTS)
    quota_site.now += A.SITE_TTL_S + 1
    A.site_takes()
    assert len(quota_site.seen) == 2 + len(A.ACCOUNTS)


def test_a_limited_account_is_left_alone_until_its_retry_after(A, quota_site):
    quota_site.limited = {"agent1": {"Retry-After": "3600"}}
    assert A.site_takes() == []
    assert [k for _, k in quota_site.seen] == ["agent1", "agent2"]
    quota_site.now += A.SITE_TTL_S + 1                                                   # the answer is old, agent1 still waits
    A.site_takes()
    assert [k for _, k in quota_site.seen][2:] == ["agent2"]
    quota_site.now += 3600
    A.site_takes()
    assert [k for _, k in quota_site.seen][3:] == ["agent1", "agent2"]


def test_with_every_account_limited_the_last_known_list_is_used(A, quota_site):
    quota_site.takes = [take("agent2")]
    A.site_takes()
    quota_site.limited = {a: {} for a in A.ACCOUNTS}
    quota_site.now += A.SITE_TTL_S + 1
    assert A.site_takes() == [take("agent2")]
    n = len(quota_site.seen)
    assert A.site_takes() == [take("agent2")] and len(quota_site.seen) == n


def test_a_writing_run_forgets_its_workspace_and_reads_the_takes_again(A, quota_site, monkeypatch):
    import sys
    A.workspace_leftovers(); A.site_takes()
    n = len(quota_site.seen)
    monkeypatch.setattr(A.sys, "argv", ["agent-account", "run", "--session", "s", "--", sys.executable, "-c", "pass"])
    assert A.main() == 0
    assert [p for p, _ in quota_site.seen[n:]] == ["/api/takes"]
    quota_site.unsaved = True
    assert list(A.workspace_leftovers()) == ["agent1"]                             # the leased one is asked again, the other three are not


def test_a_read_only_run_asks_for_no_workspace_and_a_waiting_run_asks_once(A, quota_site, monkeypatch):
    import sys
    monkeypatch.setattr(A.sys, "argv", ["agent-account", "run", "--read-only", "--session", "s", "--", sys.executable, "-c", "pass"])
    assert A.main() == 0 and A.main() == 0
    assert [p for p, _ in quota_site.seen] == ["/api/takes"]
    quota_site.takes = [take(a, tid="tk_%s" % a) for a in A.ACCOUNTS]                    # all held by others: a writer waits
    quota_site.seen.clear(); quota_site.now += A.SITE_TTL_S + 1
    monkeypatch.setattr(A.time, "sleep", lambda d: setattr(quota_site, "now", quota_site.now + d))
    monkeypatch.setattr(A.sys, "argv", ["agent-account", "run", "--wait-min", "4", "--session", "w", "--", "true"])
    assert A.main() == 75
    assert len(quota_site.seen) == 1 + len(A.ACCOUNTS)


def _run(A, monkeypatch, session="s", code="pass"):
    import sys
    monkeypatch.setattr(A.sys, "argv", ["agent-account", "run", "--session", session, "--wait-min", "0", "--", sys.executable, "-c", code])
    return A.main()


def test_a_repeated_command_that_now_makes_a_take_is_recorded_and_keeps_the_account(A, quota_site, monkeypatch):
    """The first run fails, the same command runs again at once and takes a motor: the take is recorded and no other session gets the account."""
    popen, opened = A.subprocess.Popen, []

    def spawn(*a, **k):                                                            # the second run makes the take
        opened.append(1)
        if len(opened) == 2:
            quota_site.takes = [take("agent1", tid="tk_new")]
        return popen(*a, **k)
    monkeypatch.setattr(A.subprocess, "Popen", spawn)
    assert _run(A, monkeypatch, "X") == 0 and _run(A, monkeypatch, "X") == 0
    holds = json.loads(A.STATE.read_text())["holds"]
    assert holds["agent1"]["session"] == "X" and holds["agent1"]["takes"] == ["tk_new"]
    assert lease(A, "Y", A.site_takes())[0] == "agent2"
    assert lease(A, "X", A.site_takes())[0] == "agent1"


def test_a_fresh_reading_without_an_answer_leaves_the_holds(A, quota_site, monkeypatch):
    A.site_takes()                                                                 # an empty list is known
    A._locked(lambda st: st.setdefault("holds", {}).update({"agent1": {"session": "s", "takes": ["tk_1"]}}))
    quota_site.limited = {a: {"Retry-After": "600"} for a in A.ACCOUNTS}
    assert A.site_takes(fresh=True) is None
    assert A.site_takes() == []                                                    # the choice at the start still uses the last known list
    assert _run(A, monkeypatch) == 0
    assert json.loads(A.STATE.read_text())["holds"]["agent1"]["takes"] == ["tk_1"]


# ── one account, one run (2026-12-24): what the lease log showed on 7 and 22 December ──────────────────────────────────────────────────────────────────────

def _lease_of(pid, over_min=0, session="x", **more):
    now = time.time()
    return {"session": session, "pid": pid, "since": now - 3600, "until": now - 60 * over_min if over_min else now + 600, **more}


def test_an_account_past_its_time_is_not_given_away_while_its_run_goes_on(A):
    import os
    A._locked(lambda st: st.update({"agent1": _lease_of(os.getpid(), over_min=5)}))
    assert lease(A, "s1", [])[0] == "agent2"
    A._locked(lambda st: st.update({a: _lease_of(os.getpid(), over_min=5) for a in A.ACCOUNTS}))
    got, said = lease(A, "s1", [])
    assert got is None and any("agent-account release agent3" in x for x in said)          # the way out is named


def test_a_pid_that_was_given_out_again_is_not_the_run(A):
    import os
    A._locked(lambda st: st.update({"agent1": _lease_of(os.getpid(), started="1")}))
    assert lease(A, "s1", [])[0] == "agent1"


@pytest.fixture()
def run(tmp_path):
    """``run(*command)`` starts the tool as its own process, with a site that answers slowly; returns ``(process, home)``."""
    import os, subprocess, sys, textwrap
    home = tmp_path / "home"
    (home / ".config/motres/agent_keys").mkdir(parents=True)
    for a in ("agent1", "agent2"):
        (home / f".config/motres/agent_keys/{a}.key").write_text("emk_test\n")
    runner = tmp_path / "runner.py"
    runner.write_text(textwrap.dedent('''
        import importlib.util, sys, time
        spec = importlib.util.spec_from_file_location("agent_account", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        def takes(api=None, fresh=False):
            time.sleep(1.0 if fresh else 0)
            return [{"id": "tk_1", "holder": "agent1@motresres.com", "die": "D", "config": "C", "label": "s"}]
        m.site_takes = takes
        m.workspace_leftovers = lambda api=None, accounts=None, ask=True: {}
        sys.argv = ["agent-account"] + sys.argv[2:]
        sys.exit(m.main())
    '''))
    started = []

    def go(*words, wait=True, **kw):
        p = subprocess.Popen([sys.executable, str(runner), str(ROOT / "scripts/agents/agent_account.py"), *words],
                             env=dict(os.environ, HOME=str(home)), stderr=subprocess.PIPE, text=True, **kw)
        started.append(p)
        if wait:
            assert "running as agent1" in p.stderr.readline()
            time.sleep(0.5)
        return p, home
    yield go
    for p in started:
        p.kill()


def _state(home):
    return json.loads((home / "jobs/agent_accounts/leases.json").read_text())


def _ticks(f):
    """Whether the program that writes ``f`` is still going."""
    n = f.stat().st_size
    time.sleep(0.6)
    return f.stat().st_size > n


#: a shell with a program below it that writes one letter every 0.1 s, and ends by itself after 20 s
TICK = "for i in $(seq 200); do printf x >> '%s'; sleep 0.1; done; true"


def test_the_command_of_a_killed_run_keeps_the_account_busy(A, run, tmp_path):
    import os, signal
    p, home = run("run", "--session", "s", "--", "bash", "-c", TICK % (tmp_path / "t"))
    p.kill(); p.wait()                                                                     # SIGKILL: no release, no holds
    l = _state(home)["agent1"]
    assert _ticks(tmp_path / "t")
    A._locked(lambda st: st.update({"agent1": l}))
    assert lease(A, "other", [])[0] == "agent2"
    os.kill(l["child"], signal.SIGKILL)
    time.sleep(0.3)
    assert lease(A, "other", [])[0] == "agent1"


def test_sigterm_ends_what_the_command_started_too(run, tmp_path):
    import signal
    p, home = run("run", "--session", "s", "--", "bash", "-c", "bash -c \"%s\"; true" % (TICK % (tmp_path / "t")).replace("$", "\\$"))
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=20) == 128 + signal.SIGTERM
    assert not _ticks(tmp_path / "t")
    assert "agent1" not in _state(home)


def test_a_second_signal_does_not_skip_the_release(run):
    import signal
    p, home = run("run", "--session", "s", "--", "sleep", "20")
    p.send_signal(signal.SIGTERM)
    time.sleep(0.6)                                                                        # it is asking the site for the takes now
    p.send_signal(signal.SIGTERM)
    p.wait(timeout=20)
    st = _state(home)
    assert "agent1" not in st and st["holds"]["agent1"]["takes"] == ["tk_1"]


def test_nohup_stays_nohup(run, tmp_path):
    import signal
    p, home = run("run", "--session", "s", "--", "bash", "-c", TICK % (tmp_path / "t"), preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
    p.send_signal(signal.SIGHUP)
    time.sleep(0.5)
    assert p.poll() is None and _ticks(tmp_path / "t")


def test_release_frees_only_ones_own_or_a_late_lease_and_ends_its_run(run, tmp_path):
    p, home = run("run", "--session", "s", "--ttl-min", "0.03", "--", "bash", "-c", TICK % (tmp_path / "t"))
    f = home / "jobs/agent_accounts/leases.json"
    st = _state(home); st["agent1"]["until"] = time.time() + 600; f.write_text(json.dumps(st))
    r, _ = run("release", "agent1", "--session", "other", wait=False)
    assert r.wait(timeout=30) == 1 and "in use by session 's'" in r.stderr.read()
    assert p.poll() is None and "agent1" in _state(home)
    st = _state(home); st["agent1"]["until"] = time.time() - 1; f.write_text(json.dumps(st))
    r, _ = run("release", "agent1", "--session", "other", wait=False)
    assert r.wait(timeout=30) == 0
    assert p.wait(timeout=5) == 143 and not _ticks(tmp_path / "t")
    assert "agent1" not in _state(home) and _state(home)["holds"]["agent1"]["takes"] == ["tk_1"]


def test_the_fifth_and_sixth_account_are_leased_only_when_their_key_is_there(A):
    """Owner 2026-12-25: two more accounts.  Until the owner has placed a key the account is passed over, not handed out without one."""
    assert A.ACCOUNTS == ["agent1", "agent2", "agent3", "agent4", "agent5", "agent6"]
    held = [take(a, tid="tk_" + a) for a in A.ACCOUNTS[:4]]
    (A.KEYDIR / "agent5.key").unlink()
    assert lease(A, "s1", held)[0] == "agent6"
    A.STATE.unlink()
    (A.KEYDIR / "agent5.key").write_text("\n")                    # made, but still empty: the same answer as ``status`` gives
    assert not A._has_key("agent5") and lease(A, "s1", held)[0] == "agent6"


# ── parking (owner 2026-12-25): no account is occupied while no command runs ──

@pytest.fixture()
def parking(A, quota_site, monkeypatch):
    """The site of ``quota_site`` with takes that can be parked and resumed: ``posts`` = [(path, key, body)], ``refuse`` = {path end: (status, detail)}."""
    import io, urllib.error, urllib.request
    s, get = quota_site, urllib.request.urlopen
    s.parked, s.posts, s.refuse, s.ran = [], [], {}, []

    class R(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=0):
        path, key = req.full_url.replace("http://x", ""), req.get_header("Authorization").split("emk_")[1]
        if req.get_method() == "GET":
            if path == "/api/takes":
                s.seen.append((path, key))
                return R(json.dumps({"takes": s.takes, "parked": s.parked}).encode())
            return get(req, timeout)
        s.posts.append((path, key, json.loads(req.data)))
        tid, what = path.split("/")[3:5]
        no = s.refuse.get(what)
        src, dst = (s.takes, s.parked) if what == "park" else (s.parked, s.takes)
        t = next((x for x in src if x["id"] == tid), None)
        if no is None and t is None:
            no = (404, {"code": "not_found", "message": "No such active take."})
        if no:
            raise urllib.error.HTTPError(req.full_url, no[0], "no", {}, io.BytesIO(json.dumps({"detail": no[1]}).encode()))
        src.remove(t); dst.append(dict(t, **({"holder": f"{key}@motresres.com"} if what == "resume" else {})))
        return R(json.dumps({"take": dst[-1]}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake)

    class P:
        pid = 1
        def __init__(self, argv, env=None):
            s.ran.append((env["MOTRES_AGENT_ACCOUNT"].split("@")[0], [t["id"] for t in s.takes]))
            for f in s.during:
                f(env["MOTRES_AGENT_ACCOUNT"])
        def wait(self): return 0
    s.during = []
    monkeypatch.setattr(A.subprocess, "Popen", P)
    monkeypatch.setattr(A.time, "sleep", lambda x: setattr(s, "now", s.now + x))
    return s


def _go(A, monkeypatch, session, *more):
    monkeypatch.setattr("sys.argv", ["agent-account", "run", "--session", session, "--wait-min", "1", *more, "--", "x"])
    return A.main()


def _takes_one(s, tid="tk_1", cfg="L8-F450-FL"):
    s.during = [lambda who: s.takes.append(dict(take(who.split("@")[0], tid=tid, cfg=cfg)))]


def test_a_command_leaves_no_take_behind_and_the_next_one_finds_it_again(A, parking, monkeypatch):
    s = parking
    _takes_one(s)
    assert _go(A, monkeypatch, "a") == 0
    assert s.takes == [] and [t["id"] for t in s.parked] == ["tk_1"] and "agent1" not in (json.loads(A.STATE.read_text()).get("holds") or {})
    s.during = []
    assert _go(A, monkeypatch, "b") == 0                          # another session: a free account, nothing resumed
    assert s.ran[-1] == ("agent1", [])
    assert _go(A, monkeypatch, "a") == 0
    assert s.ran[-1] == ("agent1", ["tk_1"])
    assert s.takes == [] and [p[0].split("/")[-1] for p in s.posts] == ["park", "resume", "park"]


def test_the_take_is_resumed_on_whatever_account_is_free(A, parking, monkeypatch):
    s = parking
    s.parked = [dict(take("agent3"), label="a")]                  # parked by hand: known by the session's name in the label
    st = {"agent3": {"session": "other", "pid": __import__("os").getpid(), "started": A._started(__import__("os").getpid()), "since": s.now, "until": s.now + 600}}
    A.STATE.write_text(json.dumps(st))
    assert _go(A, monkeypatch, "a") == 0
    assert s.ran == [("agent1", ["tk_1"])]


def test_the_account_it_was_on_is_preferred(A, parking, monkeypatch):
    s = parking
    s.parked = [dict(take("agent3"), label="a")]
    assert _go(A, monkeypatch, "a") == 0
    assert s.ran == [("agent3", ["tk_1"])]


def test_takes_left_by_others_are_parked_when_no_clean_account_is_free(A, parking, monkeypatch, capsys):
    s = parking
    s.takes = [take(a, tid=f"tk_{a}", cfg=a) for a in A.ACCOUNTS]
    A.STATE.write_text(json.dumps({"holds": {"agent1": {"session": "b", "takes": ["tk_agent1"], "at": 1}}}))
    assert _go(A, monkeypatch, "a") == 0
    assert s.posts[0][:2] == ("/api/take/tk_agent1/park", "agent1") and s.ran == [("agent1", [f"tk_{a}" for a in A.ACCOUNTS[1:]])]
    assert _go(A, monkeypatch, "b") == 0                          # its session gets it back
    assert "tk_agent1" in s.ran[-1][1]


def test_a_take_whose_job_runs_stays_and_the_next_account_is_asked(A, parking, monkeypatch, capsys):
    s = parking
    s.takes = [take(a, tid=f"tk_{a}", cfg=a) for a in A.ACCOUNTS]
    s.refuse["park"] = (409, {"code": "job_running", "message": "1 job(s) of this motor still run"})
    assert _go(A, monkeypatch, "a") == 75
    assert {k for _p, k, _b in s.posts} == set(A.ACCOUNTS) and len(s.posts) == len(A.ACCOUNTS) and s.ran == []
    assert "still run" in capsys.readouterr().err


def test_keep_take_holds_the_account_for_its_minutes_only(A, parking, monkeypatch):
    s = parking
    _takes_one(s)
    assert _go(A, monkeypatch, "a", "--keep-take", "30") == 0
    assert s.posts == [] and [t["id"] for t in s.takes] == ["tk_1"]
    s.during = []
    s.takes += [take(a, tid=f"tk_{a}", cfg=a) for a in A.ACCOUNTS[1:]]
    for a in A.ACCOUNTS[1:]:                                       # everything else is really busy
        (A.KEYDIR / f"{a}.key").unlink()
    A._forget_takes()
    assert _go(A, monkeypatch, "b") == 75 and s.posts == []
    assert _go(A, monkeypatch, "a", "--keep-take") == 0 and s.ran[-1][0] == "agent1" and s.posts == []
    s.now += 31 * 60
    assert _go(A, monkeypatch, "b") == 0
    assert s.posts[0][0] == "/api/take/tk_1/park" and s.ran[-1][0] == "agent1"


def test_a_refused_resume_is_said_and_the_command_runs(A, parking, monkeypatch, capsys):
    s = parking
    s.parked = [dict(take("agent1"), label="a")]
    s.refuse["resume"] = (409, {"code": "catalog_changed", "message": "The catalogue copy changed (L8-F450-FL.yaml)"})
    assert _go(A, monkeypatch, "a") == 0
    err = capsys.readouterr().err
    assert "NOT resumed" in err and "L8-F450-FL.yaml" in err and s.ran == [("agent1", [])]


def test_a_take_saved_while_parked_is_forgotten(A, parking, monkeypatch):
    s = parking
    _takes_one(s)
    _go(A, monkeypatch, "a")
    s.during, s.parked[:] = [], []
    assert _go(A, monkeypatch, "a") == 0
    assert json.loads(A.STATE.read_text())["parks"] == {}


def test_the_nameless_session_resumes_nothing(A, parking, monkeypatch):
    s = parking
    _takes_one(s)
    _go(A, monkeypatch, "unknown")
    s.during = []
    _go(A, monkeypatch, "unknown")
    assert [p[0].split("/")[-1] for p in s.posts] == ["park"]


def test_read_only_and_production_runs_neither_park_nor_resume(A, parking, monkeypatch):
    s = parking
    s.takes, s.parked = [take("agent2", tid="tk_2")], [dict(take("agent1"), label="a")]
    _go(A, monkeypatch, "a", "--read-only")
    _go(A, monkeypatch, "a", "--production")
    assert s.posts == [] and len(s.ran) == 2


def test_a_site_without_parking_gets_the_old_behaviour(A, quota_site, monkeypatch):
    s = quota_site
    s.takes = [take(a, tid=f"tk_{a}", cfg=a) for a in A.ACCOUNTS]
    monkeypatch.setattr(A.time, "sleep", lambda x: setattr(s, "now", s.now + x))
    assert _go(A, monkeypatch, "a") == 75 and {p for p, _k in s.seen} <= {"/api/takes", "/api/takes/workspace"}


#: no UTF-8, a CR LF pair, a NUL and no newline at the end: what a STEP zip or a PDF has and a text round trip changes
FILE_BYTES = b"PK\x03\x04\x00\xff\xfe\r\n\x80tail"


@pytest.fixture()
def file_site(monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            code, body, length = {"/api/file": (200, FILE_BYTES, None), "/api/list": (200, b'{"a": "\xc3\x98"}', None), "/api/none": (200, b"", None),
                                  "/api/cut": (200, FILE_BYTES, 9999)}.get(self.path, (404, b'{"detail": "no such file"}', None))
            self.send_response(code)
            self.send_header("Content-Length", str(length or len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("MOTRES_API", "http://127.0.0.1:%d" % srv.server_port)
    monkeypatch.setenv("MOTRES_AGENT_KEY", "emk_test")
    monkeypatch.delenv("MOTRES_AGENT_READONLY", raising=False)
    yield seen
    srv.shutdown(); srv.server_close()


def run_api(A, monkeypatch, *argv):
    monkeypatch.setattr("sys.argv", ["agent-account", "api", *map(str, argv)])
    return A.main()


def test_api_prints_the_answer_byte_for_byte(A, file_site, monkeypatch, capfdbinary):
    for path, want in (("/api/file", FILE_BYTES), ("/api/list", b'{"a": "\xc3\x98"}'), ("/api/none", b"")):
        assert run_api(A, monkeypatch, path) == 0
        assert capfdbinary.readouterr() == (want, b"")


def test_api_out_writes_the_file_byte_for_byte_and_says_what_it_wrote(A, file_site, monkeypatch, tmp_path, capfd):
    import hashlib
    f = tmp_path / "a b.step"
    f.write_bytes(b"an older and much longer file than the new one")
    assert run_api(A, monkeypatch, "/api/file", "--out", f) == 0
    assert f.read_bytes() == FILE_BYTES
    out, err = capfd.readouterr()
    assert out == "" and str(f) in err and "%d bytes" % len(FILE_BYTES) in err and hashlib.sha256(FILE_BYTES).hexdigest() in err and "emk_test" not in err


@pytest.mark.parametrize("path", ["/api/missing", "/api/cut"])
def test_api_out_leaves_the_file_alone_when_the_answer_is_refused_or_cut_off(A, file_site, monkeypatch, tmp_path, capfd, path):
    old, new = tmp_path / "old.pdf", tmp_path / "new.pdf"
    old.write_bytes(b"old")
    assert run_api(A, monkeypatch, path, "--out", old) == 1 and run_api(A, monkeypatch, path, "--out", new) == 1
    assert old.read_bytes() == b"old" and not new.exists()
    assert ("no such file" if path == "/api/missing" else "IncompleteRead") in capfd.readouterr().err


def test_api_out_refuses_a_place_it_cannot_write_before_anything_is_sent(A, file_site, monkeypatch, tmp_path, capfd):
    for bad in (tmp_path, tmp_path / "no" / "f.zip", ""):
        assert run_api(A, monkeypatch, "/api/file", "--out", bad) == 2
        assert "nothing was sent" in capfd.readouterr().err
    assert file_site == []


def test_api_out_says_when_the_file_could_not_be_written(A, file_site, monkeypatch, capfd):
    assert run_api(A, monkeypatch, "/api/file", "--out", "/dev/full") == 1
    assert "was not written" in capfd.readouterr().err


def test_api_does_not_pour_a_file_onto_the_screen(A, monkeypatch, capfdbinary):
    monkeypatch.setattr(A.sys.stdout, "isatty", lambda: True, raising=False)
    assert A.give_answer(FILE_BYTES) == 1
    out, err = capfdbinary.readouterr()
    assert out == b"" and b"--out FILE" in err
    assert A.give_answer(b"{}") == 0 and capfdbinary.readouterr().out == b"{}\n"
