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
