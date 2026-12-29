"""The owner's decision mail (owner 2026-12-10): To the owner's own address, a subject that reads as a decision, the key numbers, what is
missing, the link and the three answers; sent on every NEW version and on a new customer project; nothing on an unchanged re-submit, a
staff project or the owner's own action; no prices; never blocks.  tmp_path only; the sender is a fake."""
from __future__ import annotations

import pytest

from motor_ai_sim import auth_email
from motor_ai_sim.development import owner_decision_mail as ODM, routes, spec_confirmation as C, store
from tests.test_spec_submit_confirmation import CUST, TITLE, _sample_draft, _save

OWNER = "owner@example.test"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_DAILY_ONE_LETTER", "off")  # legacy immediate-mail assertions
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("OWNER_DECISION_EMAIL", OWNER)
    monkeypatch.setattr(routes.platform_agreement, "require_accepted", lambda user: None)
    monkeypatch.setattr(routes, "_require_data_agreement", lambda user: None)
    monkeypatch.setattr(routes, "_notify_staff", lambda *a, **k: None)
    sent = []
    monkeypatch.setattr(auth_email, "send", lambda to, subject, body, **k: sent.append((to, subject, body, k)) or True)
    monkeypatch.setattr(auth_email, "app_url", lambda: "https://app.example.test")
    monkeypatch.setattr(C, "lang_for", lambda email: "en")
    return sent


def _mine(sent):
    return [m for m in sent if m[3].get("kind") == "owner-decision"]


def test_a_new_submitted_version_mails_the_owner_a_decision(env):
    sent = env
    user = {"email": CUST, "role": "customer"}
    project = routes.create_project_for({"email": CUST, "role": "admin"}, {"title": TITLE, "customer_org": "Org"})
    pid = project["id"]
    _save(pid, _sample_draft(), 1)
    routes.submit_spec_for({"email": CUST, "role": "admin"}, pid, 1)
    (to, subject, body, kw), = _mine(sent)
    assert to == OWNER and kw["kind"] == "owner-decision"
    assert subject == f"[AeroStator] DECISION: new specification - start the calculation? {TITLE}"
    assert f"Submitted by: {CUST}" in body and "Organisation: Org" in body
    for line in ("Continuous: 0.6 N·m at 2000 rpm, continuous", "Maximum speed: 3000 rpm", "Size envelope: 90 x 40 mm",
                 "Mass target: 0.45 kg active / 0.65 kg complete", "Completeness:"):
        assert line in body
    assert f"https://app.example.test/projects/{pid}/specification" in body
    for a in ("1) Simulate on existing sizes", "2) Optimise geometry", "3) Not now"):
        assert a in body
    for banned in ("1234", "777", "eur", "secret note", "price", "budget", "cost", "quote"):
        assert banned not in body.lower()
    assert all(m[0] != CUST or m[3].get("kind") != "owner-decision" for m in sent)    # nothing of this mail goes to the customer


def test_an_unchanged_resubmit_sends_nothing_and_a_changed_one_sends_again(env):
    sent = env
    user = {"email": CUST, "role": "admin"}
    pid = routes.create_project_for(user, {"title": TITLE, "customer_org": "Org"})["id"]
    _save(pid, _sample_draft(), 1)
    routes.submit_spec_for(user, pid, 1)
    assert len(_mine(sent)) == 1
    cur = store.load_json(pid, "draft.json", {})
    again = routes.submit_spec_for(user, pid, int(cur["revision"]))
    assert again.get("unchanged") is True and len(_mine(sent)) == 1
    d = _sample_draft()
    d["fields"]["1_6"] = {"status": "filled", "value": {"maximum_rpm": 3500}}
    _save(pid, d, int(store.load_json(pid, "draft.json", {})["revision"]))
    routes.submit_spec_for(user, pid, int(store.load_json(pid, "draft.json", {})["revision"]))
    mails = _mine(sent)
    assert len(mails) == 2 and "Changed since v1:" in mails[1][2]


def test_a_new_customer_project_mails_the_owner_and_a_staff_project_does_not(env, monkeypatch):
    sent = env
    monkeypatch.setattr(routes.access, "is_engineer", lambda user: user.get("role") == "admin")
    routes.create_project_for({"email": CUST, "role": "customer"}, {"customer_org": "Org"})
    (to, subject, body, _kw), = _mine(sent)
    assert to == OWNER and subject.startswith("[AeroStator] DECISION: new customer project - start the calculation?")
    assert "no specification is submitted yet" in body and "3) Not now" in body and "price" not in body.lower()
    routes.create_project_for({"email": "staff@example.test", "role": "admin"}, {"title": "Internal", "customer_org": "Org"})
    assert len(_mine(sent)) == 1


def test_the_owner_is_not_mailed_about_his_own_action_and_nothing_configured_sends_nothing(env, monkeypatch):
    sent = env
    routes.create_project_for({"email": OWNER, "role": "customer"}, {"customer_org": "Org"})
    assert _mine(sent) == []
    monkeypatch.delenv("OWNER_DECISION_EMAIL")
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    monkeypatch.delenv("NDA_NOTIFY_EMAIL", raising=False)
    assert ODM.owner_address() == ""
    routes.create_project_for({"email": CUST, "role": "customer"}, {"customer_org": "Org"})
    assert _mine(sent) == []


def test_the_address_falls_back_to_the_first_admin_then_the_nda_address(monkeypatch):
    monkeypatch.delenv("OWNER_DECISION_EMAIL", raising=False)
    monkeypatch.setenv("ADMIN_EMAILS", " a@example.test , b@example.test")
    monkeypatch.setenv("NDA_NOTIFY_EMAIL", "support@example.test")
    assert ODM.owner_address() == "a@example.test"
    monkeypatch.delenv("ADMIN_EMAILS")
    assert ODM.owner_address() == "support@example.test"


def test_a_failing_mail_never_blocks_the_submit_or_the_project(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(auth_email, "send", boom)
    user = {"email": CUST, "role": "admin"}
    pid = routes.create_project_for({"email": CUST, "role": "customer"}, {"customer_org": "Org"})["id"]
    _save(pid, _sample_draft(), 1)
    assert routes.submit_spec_for(user, pid, 1)["version"]["version"] == 1


# ── a draft with the key numbers that is still not submitted (owner 2026-12-10) ───────────────────────────────────────────────

import time as _time


def _customer_project(sent_env):
    return routes.create_project_for({"email": CUST, "role": "customer"}, {"customer_org": "Org"})["id"]


def _draft_at(pid, draft, hours_ago):
    iso = _time.strftime("%Y-%m-%dT%H:%M:%S+00:00", _time.gmtime(_time.time() - hours_ago * 3600))
    store.save_json(pid, "draft.json", {"draft": draft, "revision": 3, "schema_version": 2, "version": None, "updated_at": iso})


def test_a_stale_unsubmitted_draft_with_key_numbers_mails_the_owner_once(env):
    sent = env
    pid = _customer_project(sent)
    sent.clear()
    _draft_at(pid, _sample_draft(), hours_ago=5)
    assert ODM.send_unsubmitted() == [] and _mine(sent) == []                       # not stale yet
    _draft_at(pid, _sample_draft(), hours_ago=30)
    assert ODM.send_unsubmitted() == [pid]
    (to, subject, body, kw), = _mine(sent)
    assert to == OWNER and kw["kind"] == "owner-decision"
    assert subject.startswith("[AeroStator] DECISION: specification NOT SUBMITTED - start the calculation?")
    assert "NO specification is submitted" in body and "did not change for 30 h" in body
    assert "Continuous: 0.6 N·m at 2000 rpm, continuous" in body and "Size envelope: 90 x 40 mm" in body
    assert f"https://app.example.test/projects/{pid}/specification" in body and "3) Not now" in body
    for banned in ("1234", "777", "eur", "secret note", "price", "budget", "cost", "quote"):
        assert banned not in body.lower()
    assert ODM.send_unsubmitted() == [] and len(_mine(sent)) == 1                    # once for this content
    d = _sample_draft()
    d["fields"]["additional_requirements"] = {"status": "filled", "value": "another note"}
    _draft_at(pid, d, hours_ago=30)
    assert ODM.send_unsubmitted() == []                                              # a free-text change is not material
    d["fields"]["1_6"] = {"status": "filled", "value": {"maximum_rpm": 3500}}
    _draft_at(pid, d, hours_ago=2)
    assert ODM.send_unsubmitted() == []                                              # material, but not stale again yet
    _draft_at(pid, d, hours_ago=26)
    assert ODM.send_unsubmitted() == [pid] and len(_mine(sent)) == 2


def test_what_is_not_a_candidate_sends_nothing(env):
    sent = env
    pid = _customer_project(sent)
    sent.clear()
    from tests.test_development_core import _all_unknown_draft
    _draft_at(pid, _all_unknown_draft(), hours_ago=99)                                # no application, no operating point
    assert ODM.send_unsubmitted() == []
    _draft_at(pid, _sample_draft(), hours_ago=99)
    store.mutate_project(pid, lambda p: p.update(owner_engineer="eng@example.test"))   # an engineer took it over
    assert ODM.send_unsubmitted() == []
    store.mutate_project(pid, lambda p: p.update(owner_engineer=""))
    store.mutate_project(pid, lambda p: p.update(status="closed"))
    assert ODM.send_unsubmitted() == []
    store.mutate_project(pid, lambda p: p.update(status="spec"))
    store.save_json(pid, "spec/index.json", {"versions": [{"version": 1}]})          # submitted once: this path is not for it
    assert ODM.send_unsubmitted() == [] and _mine(sent) == []


def test_a_failed_send_is_retried_and_the_report_has_a_line_per_draft(env, monkeypatch):
    sent = env
    pid = _customer_project(sent)
    sent.clear()
    _draft_at(pid, _sample_draft(), hours_ago=40)
    lines = ODM.report_lines()
    assert len(lines) == 1 and lines[0][2] == pid and "NOT submitted" in lines[0][1] and "decision mail due" in lines[0][1]
    ok = auth_email.send
    monkeypatch.setattr(auth_email, "send", lambda *a, **k: False)
    assert ODM.send_unsubmitted() == []                                                # not recorded: due again next run
    monkeypatch.setattr(auth_email, "send", ok)
    assert ODM.send_unsubmitted() == [pid]
    assert "decision mail sent" in ODM.report_lines()[0][1]


def test_the_daily_run_hook_never_raises(env, monkeypatch):
    from motor_ai_sim.owner_report import run as R
    assert R.send_unsubmitted_decisions(_time.time()) == ""
    monkeypatch.setattr(ODM, "send_unsubmitted", lambda now=None, hours=24.0: (_ for _ in ()).throw(RuntimeError("boom")))
    assert "could not be sent" in R.send_unsubmitted_decisions(_time.time())
