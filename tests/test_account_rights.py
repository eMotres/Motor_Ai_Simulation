"""An account that ends takes along what its ADDRESS was given in other stores (``account_rights``): projects, productions, dies, the approval of the 3-D
downloads, a recorded NDA, held motors, own computing servers.  A new account under the same address starts with nothing; the audit lists what ended; what was
written stays.

Made-up people and stores in a temporary folder.  Nothing is mailed, nothing is computed.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim import account_lifecycle as AL
from motor_ai_sim import admin_audit as AA
from motor_ai_sim import motor_access, nda_preapproval, takes
from motor_ai_sim import platform_agreement as PA
from motor_ai_sim import users as U
from motor_ai_sim.api import app
from motor_ai_sim.development import store as PS
from motor_ai_sim.development.motors import _key
from motor_ai_sim.production import store as PRS
from motor_ai_sim.verification import engine as ENG
from motor_ai_sim.verification import service as SV
from motor_ai_sim.verification import store as VS

ADMIN, ANNA, BEN = "admin@example.test", "anna@factory.example.test", "ben@example.test"
DIE, CFG = "RIGHTS 40", "L40"
GRANT = f"{DIE}/{CFG}"
PW = "a long and odd pass phrase 4711"
client = TestClient(app)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    from motor_ai_sim import auth, auth_email as E, comm_prefs as CP, newsletter as N, sessions as S
    from motor_ai_sim.routes import family as fam
    dirs = {"MOTRES_LEGAL_ROOT": "legal", "MOTRES_DIRECTORY_ROOT": "directory", "MOTRES_PROJECTS_ROOT": "projects", "MOTRES_PRODUCTION_ROOT": "production",
            "SHARED_ROOT": "shared", "WORKSPACES_ROOT": "works", "PUBLISHED_ROOT": "published", "SUPPORT_STORE_DIR": "support", "CLUSTER_MONITOR_DIR": "cluster",
            "MOTOR_AI_SIM_LOG_DIR": "logs"}
    for name, folder in dirs.items():
        (tmp_path / folder).mkdir()
        monkeypatch.setenv(name, str(tmp_path / folder))
    (tmp_path / "shared" / "dies").mkdir()
    shutil.copy2(Path(__file__).resolve().parents[1] / "config" / "motor_config.yaml", tmp_path / "shared" / "motor_config.yaml")
    for name in ("MOTRES_VERIFICATION_ROOT", "CATALOG_GRANT_ALL_REGISTERED", "ADMIN_AUDIT_FILE", "MOTOR_AI_SIM_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AUTH_SECRET", "test-secret-not-the-real-one")
    monkeypatch.setenv("PUBLIC_EXHIBIT", "0")
    monkeypatch.delitem(fam.__dict__, "_DIES_DIR", raising=False)
    fam._TREE_CACHE.clear()
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(S, "_SESSIONS_FILE", tmp_path / ".sessions.json")
    monkeypatch.setattr(S, "_EVENTS_FILE", tmp_path / "auth_events.jsonl")
    monkeypatch.setattr(N, "_STORE_FILE", tmp_path / "newsletter.json")
    monkeypatch.setattr(CP, "_ROOT", tmp_path)
    monkeypatch.setattr(motor_access, "_DIE_ACCESS_FILE", tmp_path / "die_access.json")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    monkeypatch.setattr(SV, "BACKGROUND", False)
    monkeypatch.setattr(PA, "_CACHE", {"sig": None, "rows": []})
    sent = []
    monkeypatch.setattr(E, "send", lambda to, subject, body, **kw: sent.append((to, subject)) or True)
    U.create_user(ADMIN, PW, role="admin", name="Admin")
    U.create_user(BEN, PW, role="user", name="Ben")
    U.create_user(ANNA, PW, role="user", name="Anna")
    yield {"tmp": tmp_path, "sent": sent, "admin": sign_in(ADMIN), "ben": sign_in(BEN)}
    fam._TREE_CACHE.clear()


def sign_in(email, password=PW):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def member(email, role, **more):
    return {"email": email, "role": role, **more}


def project(pid, members, invites=(), **more):
    PS.create_project({"id": pid, "title": pid.title(), "customer_org": "Org", "status": "spec", "created_at": "t", "updated_at": "t", "owner_engineer": "", "notes": "",
                       "linked_motors": [], "pending_invites": list(invites), "members": list(members), **more})


def production(members):
    PRS.save_file(DIE, CFG, "production.json", {"die": DIE, "config": CFG, "title": {"en": "Forty", "zh": "Forty"}, "status": "active", "current_revision": "1.0",
                                                "members": list(members)})


def approved_case(user):
    cid = VS.new_case_id()
    VS.append(cid, "case_created", {"user": user, "application": {"legal_name": "Factory Ltd"}, "nda": {}})
    VS.append(cid, "status_changed", {"status": ENG.VERIFIED, "reason": "checked"}, actor="admin:" + ADMIN)
    VS.append(cid, "access_granted", {"reason": "checked"}, actor="admin:" + ADMIN)
    return cid


def fill(world):
    """Everything Anna can hold, with Ben beside her."""
    U.set_nda(ANNA, True, "2026-10-01", by=ADMIN)
    U.set_motor_grants(ANNA, all_motors=False, dies=["GIVEN BY HAND"], configs=[GRANT])
    U.add_grant_source(ANNA, GRANT, "project:alpha")
    project("alpha", [member(BEN, "owner"), member(ANNA, "engineer", sees_prices=True)], linked_motors=[{"die": DIE, "config": CFG, "status": "current"}],
            project_motor_grants={_key(DIE, CFG): {"grant_key": GRANT, "emails": [ANNA], "sourced": [ANNA]}})
    project("beta", [member(BEN, "owner")], invites=[member(ANNA, "customer", created_at="t")])
    PS.append_jsonl("alpha", "thread.jsonl", {"id": "m1", "author_email": ANNA, "created_at": "2026-12-01T10:00:00+00:00", "text": "the shaft is 12 mm"})
    production([member(BEN, "engineer"), member(ANNA, "oem", categories=["cnc"], company_id="co_1")])
    PRS.save_file(DIE, CFG, "threads.json", {"threads": [{"id": "t1", "part_id": None, "messages": [
        {"id": "p1", "author_email": ANNA, "text": {"en": "we can mill it", "zh": "we can mill it", "src_lang": "en"}, "created_at": "2026-12-01T10:00:00Z"}]}]})
    motor_access.set_die_access(DIE, visibility="selected", clients=[ANNA, BEN])
    world["case"] = approved_case(ANNA)
    nda_preapproval.add(ANNA, "2026-09-24", "Factory NDA, accepted 2026-09-24", by=ADMIN)
    takes.set_limit(ANNA, 3, ADMIN)
    world["take"] = takes.create("HELD 40", "L10", "config", ANNA, "", "tooth width", "f" * 8)
    (takes.layer_dir(world["take"]["id"]) / "dies").mkdir(parents=True)


def delete(world, email=ANNA):
    r = client.delete(f"/api/auth/users/{email}", headers=world["admin"])
    assert r.status_code == 200, r.text
    return r.json()


def sign_up_again():
    pw = "another odd pass phrase 0815"
    assert U.register_self(ANNA, pw, "Anna") == "created"
    U.mark_verified(ANNA, by="link")                        # the click in the confirmation mail
    return sign_in(ANNA, pw)


def test_a_new_account_under_the_address_of_a_deleted_one_starts_with_nothing(world):
    fill(world)
    U.mark_verified(ANNA, by="link")                        # only a proven address takes an open invitation up
    before = sign_in(ANNA)
    assert client.get("/api/projects/alpha", headers=before).status_code == 200
    assert client.get("/api/projects/beta", headers=before).status_code == 200                 # the sign-in took the open invitation up
    assert client.get(f"/api/production/{DIE}/{CFG}", headers=before).status_code == 200
    assert SV.is_verified(ANNA)
    assert delete(world)["ok"] is True

    again = sign_up_again()
    assert client.get("/api/projects", headers=again).json()["projects"] == []
    for path in ("/api/projects/alpha", "/api/projects/beta", f"/api/production/{DIE}/{CFG}"):
        assert client.get(path, headers=again).status_code in (403, 404), path
    assert client.get("/api/production", headers=again).json()["productions"] == []
    assert motor_access.get_die_access(DIE) == {"visibility": "selected", "clients": [BEN]}
    assert not U.get_nda(ANNA)["signed"]
    assert not SV.is_verified(ANNA) and SV.governing_case(ANNA) is None
    assert takes.of_holder(ANNA) == [] and takes.limit_for(takes.read(), ANNA) == takes.DEFAULT_TAKE_LIMIT
    # the others keep what they had, and the project no longer counts a grant of hers
    assert client.get("/api/projects/alpha", headers=world["ben"]).status_code == 200
    assert client.get(f"/api/production/{DIE}/{CFG}", headers=world["ben"]).status_code == 200
    assert PS.get_project("alpha")["project_motor_grants"][_key(DIE, CFG)]["emails"] == []
    assert PS.membership_projects(ANNA) == [] and PS.membership_projects(BEN) == ["alpha", "beta"]


def test_who_wrote_what_stays_readable_and_the_trace_is_not_sent_out(world):
    fill(world)
    delete(world)
    thread = client.get("/api/projects/alpha/thread", headers=world["ben"])
    assert [m["text"] for m in thread.json()["messages"]] == ["the shaft is 12 mm"]
    assert json.loads((PS.path_for("alpha") / "thread.jsonl").read_text(encoding="utf-8").splitlines()[0])["author_email"] == ANNA
    threads = client.get(f"/api/production/{DIE}/{CFG}/threads", headers=world["ben"]).json()["threads"]
    assert threads[0]["messages"][0]["author_email"] == ANNA and threads[0]["messages"][0]["text"]["en"] == "we can mill it"
    record = PRS.load_file(DIE, CFG, "production.json")
    assert [m["email"] for m in record["members"]] == [BEN]
    from motor_ai_sim import account_rights as AR
    for doc, role in ((record, "oem"), (PS.get_project("alpha"), "engineer")):                  # that she took part is kept beside the record, not in it
        assert "former_members" not in doc
        assert [(m["email"], m["role"], m["reason"]) for m in AR.former_members(doc)] == [(ANNA, role, "account_deleted")]
    assert AR.former_members(PS.get_project("beta")) == []                                      # an invitation that was never taken up
    for path in ("/api/projects", "/api/projects/alpha", "/api/production", f"/api/production/{DIE}/{CFG}"):
        r = client.get(path, headers=world["ben"])
        assert r.status_code == 200 and "former" not in r.text and ANNA not in r.text, path
    audit = [json.loads(line) for line in (PS.path_for("alpha") / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    mine = [(r["action"], r["entity_id"], r["actor_email"], r["details"].get("reason")) for r in audit if r["entity"] == "member"]
    assert mine == [("sees_prices", ANNA, ADMIN, None), ("remove", ANNA, ADMIN, "account_deleted")]


def test_the_administrators_audit_lists_everything_that_ended(world):
    fill(world)
    delete(world)
    found = client.get("/api/admin/audit", params={"subject": ANNA}, headers=world["admin"]).json()["entries"]      # by the address
    lines = [line for r in found if r["action"] == "user.rights_end" for line in r["details"]["rights"]]
    assert sorted(lines) == sorted([
        "account: role user", f"account: NDA signed 2026-10-01 ({ADMIN})", "motors: die GIVEN BY HAND", f"motors: configuration {GRANT} (project:alpha)",
        "project alpha: engineer, sees the prices", "project beta: open invitation as customer",
        f"production {DIE} / {CFG}: oem; parts: cnc; company co_1", f"die {DIE}: selected client", f"3-D downloads: approved (case {world['case']})",
        "NDA recorded for the address: signed 2026-09-24, Factory NDA, accepted 2026-09-24", "may hold 3 motors at a time",
        f"held motor: HELD 40 / L10 ({world['take']['id']}; its working copy is kept)"])
    assert {r["actor"] for r in found if r["action"] == "user.rights_end"} == {ADMIN}
    assert ANNA not in AA.audit_path().read_text(encoding="utf-8")                              # the person is a pseudonym there
    assert takes.layer_dir(world["take"]["id"]).is_dir()                                        # the unsaved work is still on the disk
    # her new account does not read the rows of the old one
    assert client.get("/api/account/admin_access", headers=sign_up_again()).json()["entries"] == []


def test_the_own_computing_servers_and_the_help_chat_end_with_the_account(world):
    from motor_ai_sim import compute_nodes as CN
    from motor_ai_sim.development import spec_assistant_history as H
    nid, token = CN.create_node(ANNA, "workshop")
    _, bens = CN.create_node(BEN, "bens")
    CN.set_pref(ANNA, CN.PREF_OWN_ONLY)
    works = world["tmp"] / "works" / "anna"
    waits, away = (CN.submit(ANNA, "ws", str(works), "selftest.cpu", {"n": 10})["run_id"] for _ in range(2))
    assert CN.lease_to_region(away, "region:us")
    H.append_general(ANNA, [{"role": "user", "text": "which bearing fits"}])
    H.append_general(BEN, [{"role": "user", "text": "which wire fits"}])

    def asks(tok):
        return client.post("/api/nodes/jobs/lease", json={"version": CN.platform_version()}, headers={"Authorization": "Bearer " + tok})
    assert delete(world)["ok"] is True
    assert (asks(token).status_code, asks(bens).status_code) == (401, 200)
    again = sign_up_again()
    mine = client.get("/api/nodes", headers=again).json()
    assert (mine["nodes"], mine["pref"]) == ([], CN.DEFAULT_PREF)
    _, fresh = CN.create_node(ANNA, "another")
    assert asks(fresh).json()["job"] is None and CN.get_job(waits)["state"] == CN.CANCELLED           # what waited goes to nobody
    assert CN.finish_region(away, True, result={"torque": 1})["state"] == CN.CANCELLED and not works.exists()    # what comes back is not filed
    assert H.load_general(ANNA) == [] and [m["text"] for m in H.load_general(BEN)] == ["which wire fits"]
    lines = [line for r in AA.read(50, action="user.rights_end") for line in r["details"]["rights"]]
    assert sorted(lines) == sorted(["account: role user", f"own computing server: workshop ({nid})", "computations go to: own_only",
                                    f"computation on the way to a server: selftest.cpu ({waits})", f"computation on the way to a server: selftest.cpu ({away})"])


def test_a_long_list_is_written_in_full(world):
    for n in range(45):
        project("p%02d" % n, [member(BEN, "owner"), member(ANNA, "customer")])
    delete(world)
    rows = AA.read(50, action="user.rights_end")
    lines = [line for r in rows for line in r["details"]["rights"]]
    assert len(rows) == 3 and {r["details"]["part"] for r in rows} == {"1/3", "2/3", "3/3"}
    assert {line for line in lines if line.startswith("project ")} == {"project p%02d: customer" % n for n in range(45)}


def test_a_store_that_fails_is_named_and_does_not_stop_the_others(world, monkeypatch):
    fill(world)
    real = motor_access.drop_client
    monkeypatch.setattr(motor_access, "drop_client", lambda email: (_ for _ in ()).throw(OSError("disk")))
    rep = delete(world)
    assert rep["ok"] is False and "dies (OSError)" in rep["steps"]["rights"] and rep["steps"]["users"] == 1
    assert PS.get_project("alpha")["members"] == [member(BEN, "owner")] and not SV.is_verified(ANNA)
    assert ANNA in motor_access.get_die_access(DIE)["clients"]
    assert [r["details"]["not_ended"] for r in AA.read(50, action="user.rights_end") if "not_ended" in r["details"]] == [["dies (OSError)"]]
    monkeypatch.setattr(motor_access, "drop_client", real)
    assert AL.reapply_deletions()["rights_ended"] == 1                                          # the same command as after a restore finishes it
    assert motor_access.get_die_access(DIE)["clients"] == [BEN]


def test_a_refusal_of_the_downloads_outlives_the_account(world):
    cid = approved_case(ANNA)
    SV.admin_deny(cid, ADMIN, "refused after a look at the company")
    delete(world)
    sign_up_again()
    assert SV.governing_case(ANNA)["id"] == cid and SV.governing_case(ANNA)["status"] == ENG.DENIED


def test_an_open_application_ends_with_the_account_until_an_administrator_approves_it(world):
    cid = VS.new_case_id()
    long_ago = 1_700_000_000.0
    VS.append(cid, "case_created", {"user": ANNA, "application": {"legal_name": "Factory Ltd"}, "nda": {}}, now=long_ago)
    VS.append(cid, "status_changed", {"status": ENG.MORE_INFORMATION_REQUIRED, "reason": "a website"}, now=long_ago)
    delete(world)
    world["sent"].clear()
    assert SV.sweep()["reminded"] == SV.sweep()["escalated"] == 0 and world["sent"] == []       # nobody writes to a deleted account
    assert SV.waiting_cases() == []
    SV._transition(cid, ENG.Decision(ENG.VERIFIED, [{"code": "x", "text": "x"}]), "reply", False)        # a check does not bring it back
    assert not SV.is_verified(ANNA)
    SV.admin_approve(cid, ADMIN, "asked again and checked")
    assert SV.is_verified(ANNA)


def test_the_data_use_rules_answer_as_before(world):
    """A PRIVATE account keeps its projects and productions out of the data use after it is gone."""
    project("private-one", [member(ANNA, "owner")], linked_motors=[{"die": "HERS 40", "config": "A", "status": "current"}])
    production([member(ANNA, "owner")])
    with open(world["tmp"] / "legal" / "platform_agreement_acceptances.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": "a1", "ts": 1000.0, "key": "user:" + ANNA, "mode": "PRIVATE", "version": "v1"}) + "\n")
    keep = lambda d: {k: d[k] for k in ("emails", "project_ids", "motors", "productions")}      # noqa: E731
    before, allowed = keep(PA.dataset_exclusions()), PA.training_allowlist()["projects"]
    assert before["project_ids"] == ["private-one"] and {"die": DIE, "config": CFG} in before["productions"]
    delete(world)
    assert PS.get_project("private-one")["members"] == [] and PRS.load_file(DIE, CFG, "production.json")["members"] == []
    assert keep(PA.dataset_exclusions()) == before and PA.training_allowlist()["projects"] == allowed == {}


def test_an_account_that_moves_to_the_other_server_keeps_its_memberships(world):
    fill(world)
    AL.purge(ANNA, actor=ADMIN, reason="region_migrated")
    assert ANNA in [m["email"] for m in PS.get_project("alpha")["members"]]
    assert SV.is_verified(ANNA) and AA.read(10, action="user.rights_end") == []
    AL.reapply_deletions()
    assert ANNA in [m["email"] for m in PS.get_project("alpha")["members"]]


def test_a_withdrawn_invitation_leaves_nothing_behind(world):
    guest = "guest@example.test"
    assert client.post("/api/admin/invite", headers=world["admin"], json={"email": guest, "role": "user", "motors": []}).status_code == 200
    project("alpha", [member(BEN, "owner"), member(guest, "customer")])
    production([member(BEN, "engineer"), member(guest, "oem")])
    assert client.delete(f"/api/admin/invites/{guest}", headers=world["admin"]).status_code == 200
    assert [m["email"] for m in PS.get_project("alpha")["members"]] == [BEN]
    assert [m["email"] for m in PRS.load_file(DIE, CFG, "production.json")["members"]] == [BEN]
    lines = [x for r in AA.read(10, action="user.rights_end", subject=guest) for x in r["details"]["rights"]]
    assert lines == ["account: role user", "project alpha: customer", f"production {DIE} / {CFG}: oem"]


def test_memberships_that_come_back_with_a_backup_end_again(world):
    fill(world)
    backup = {p: p.read_bytes() for p in (PS.path_for("alpha") / "project.json", PRS.path_for(DIE, CFG) / "production.json")}
    delete(world)
    for p, data in backup.items():
        p.write_bytes(data)
    assert ANNA in [m["email"] for m in PS.get_project("alpha")["members"]]
    rep = AL.reapply_deletions()
    assert (rep["rights_ended"], rep["rights_failed"]) == (1, 0)
    assert [m["email"] for m in PS.get_project("alpha")["members"]] == [BEN]
    assert [m["email"] for m in PRS.load_file(DIE, CFG, "production.json")["members"]] == [BEN]


def test_the_count_of_rights_without_an_account_changes_nothing(world, capsys):
    from motor_ai_sim import account_rights as AR, compute_nodes as CN
    left, back, moved, unknown = "left@example.test", "back@example.test", "moved@example.test", "unknown@example.test"
    for email, reason in ((left, "admin"), (back, "self_request_due"), (moved, "admin"), (moved, "region_migrated")):
        AL._append_register(AL.subject_hash(email), "ws", actor="admin", reason=reason)
    U.create_user(back, PW, role="user", name="Back")
    project("alpha", [member(BEN, "owner")] + [member(e, "customer") for e in (left, back, moved)], invites=[member(unknown, "customer")])
    production([member(left, "oem"), member(BEN, "engineer")])
    motor_access.set_die_access(DIE, visibility="selected", clients=[left, BEN])
    server = CN.create_node(left, "workshop")[0]
    CN.create_node(BEN, "bens")
    files = {p: p.read_bytes() for p in world["tmp"].rglob("*") if p.is_file() and not p.name.endswith(".lock")}
    out = AR.leftovers()
    assert out["deleted"] == {"addresses": 1, "projects": 1, "productions": 1, "dies": 1, "nodes": 1}
    assert out["signed_up_again"] == {"addresses": 1, "projects": 1}
    assert out["no_account"] == {"addresses": 2, "projects": 2}                                 # an open invitation; an account that moved away
    assert out["deletions_on_the_register"] == 2 and out["stores_not_read"] == {}
    assert "@" not in json.dumps(out)
    assert AR.leftovers(names=True)["deleted"]["names"] == {left: ["project alpha: customer", f"production {DIE} / {CFG}: oem", f"die {DIE}: selected client",
                                                                 f"own computing server: workshop ({server})"]}
    assert AL._main(["leftovers"]) == 0 and json.loads(capsys.readouterr().out) == out
    assert {p: p.read_bytes() for p in files} == files
    assert {p for p in world["tmp"].rglob("*") if p.is_file() and not p.name.endswith(".lock")} == set(files)
