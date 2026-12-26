"""Operations of the assistant that belong to no open project and no production (owner 2026-12-25): the person's own settings, a new project, the state in the lists, the
directory, a support ticket.  Generic fixtures."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from motor_ai_sim import assistant_mine as AM, display_state as DS, support_store, ticket_store, users as U
from motor_ai_sim.development import store as PS
from motor_ai_sim.directory import service
from motor_ai_sim.routes import account
from tests.test_assistant_projects import projects  # noqa: F401
from tests.test_production_access import CONFIG, DIE, ENGINEER, prod_env  # noqa: F401
from tests.test_production_order import env  # noqa: F401

VALID = {"list.state": {"name": "Beta pump", "state": "parked"}, "project.new": {"title": "New drive"}, "company.card": {"company": "Generic Machining Ltd", "phone": "+49 30 1"},
         "person.card": {"person": "New Person", "phone": "+49 30 2"}, "ticket.state": {"ticket": "The page is empty", "state": "resolved"}, "my.settings": {"name": "Engineer Two"}}
ADMINS = ("company.card", "person.card", "ticket.state")


@pytest.fixture()
def mine(projects, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("motor_ai_sim.workspace.shared_root", lambda: tmp_path / "shared")
    monkeypatch.setattr(DS, "_path", lambda: tmp_path / "display_state.json", raising=False)
    monkeypatch.setenv("MOTRES_DIGEST_ROOT", str(tmp_path / "digests"))
    monkeypatch.setattr(support_store, "root", lambda: tmp_path)
    monkeypatch.setattr(account, "_prefs_path", lambda: str(tmp_path / "prefs.json"))
    projects["ticket"] = ticket_store.create("customer@example.com", "bug", "The page is empty", "text")["id"]
    return projects


def ask(env, op, who=None, **given):  # noqa: F811
    r = env["client"].post("/api/assistant/prepare", headers=env[who or ("admin" if op in ADMINS else "engineer")], json={"name": op, "input": {k: str(v) for k, v in given.items()}, "sid": "tab1"})
    assert r.status_code == 200, r.text
    return r.json()["operation"]


def push(env, card, who=None, what="confirm"):  # noqa: F811
    return env["client"].post(f"/api/assistant/cards/{card['id']}/{what}", headers=env[who or ("admin" if card["name"] in ADMINS else "engineer")])


def done(env, card, who=None):  # noqa: F811
    r = push(env, card, who)
    assert r.status_code == 200, r.text
    return r.json()


def refused(env, op, who=None, **given):  # noqa: F811
    card = ask(env, op, who, **given)
    assert card["kind"] == "refused", card
    return card["reason"]


def rows(card):
    assert card["kind"] == "fields" and card["own"] is True, card
    return {r["field"]["en"]: (r["was"]["en"], r["now"]["en"]) for r in card["rows"]}


def state(key):
    return DS.effective(key.partition(":")[0], key, "spec")["state"]


def everything(env):  # noqa: F811
    return repr((state("project:beta"), PS.list_projects(), service.list_companies(), service.list_people(), ticket_store.list_all(), U.get_user(ENGINEER).get("name"), account._prefs_load()))


# ── the same for all ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("op", VALID)
def test_a_card_writes_nothing_one_press_writes_once(mine, op):
    before = everything(mine)
    card = ask(mine, op, **VALID[op])
    assert card["kind"] == "fields" and card["rows"] and everything(mine) == before
    with ThreadPoolExecutor(4) as pool:
        out = list(pool.map(lambda _: push(mine, card), range(4)))
    assert [r.status_code for r in out] == [200] * 4, out[0].text
    assert len({r.text for r in out}) == 1 and out[0].json()["tab"] == card["tab"] == AM.TAB[op]
    after = everything(mine)
    assert after != before and push(mine, card).status_code == 200 and everything(mine) == after


@pytest.mark.parametrize("op", VALID)
def test_who_may_not(mine, op):
    who = {"my.settings": None}.get(op, "engineer" if op in ADMINS else "customer_eng")
    if who:
        assert refused(mine, op, who, **VALID[op]) == "no_right"
    r = mine["client"].post("/api/assistant/prepare", json={"name": op, "input": VALID[op]})
    assert r.status_code == 401


@pytest.mark.parametrize("op", VALID)
def test_a_card_is_one_persons_and_closed_is_closed(mine, op):
    card, before = ask(mine, op, **VALID[op]), everything(mine)
    other = "engineer" if op in ADMINS else "admin"
    assert push(mine, card, other).status_code == 404 and push(mine, card, other, "dismiss").status_code == 404
    assert push(mine, card, what="dismiss").status_code == 200 and push(mine, card).status_code == 409 and everything(mine) == before


def test_the_right_is_asked_again_at_the_press(mine, monkeypatch):
    card, before = ask(mine, "company.card", **VALID["company.card"]), everything(mine)
    monkeypatch.setitem(AM.OPS, "company.card", (lambda user: False, AM.OPS["company.card"][1]))
    assert push(mine, card).status_code == 403 and everything(mine) == before


def test_an_agent_does_not_press_and_has_no_settings(mine, monkeypatch):
    kept = U.get_user
    monkeypatch.setattr(U, "get_user", lambda e: {**(kept(e) or {}), "kind": "agent"} if e == ENGINEER else kept(e))
    assert refused(mine, "my.settings", name="Robot") == "no_right"


# ── Active / Parked / Archived ───────────────────────────────────────────────

def test_a_project_and_a_production_change_their_place_in_the_lists(mine):
    card = ask(mine, "list.state", name="Beta pump", state="parked", reason="waits for the customer")
    assert rows(card) == {"Shown in the lists as": ("Active", "Parked"), "Reason": ("", "waits for the customer")}
    assert done(mine, card)["project_id"] == "beta" and state("project:beta") == "parked"
    assert refused(mine, "list.state", name="Beta pump", state="parked") == "already_so"
    made = done(mine, ask(mine, "list.state", name="Generic production", state="archived"))
    assert (made["die"], made["config"]) == (DIE, CONFIG)


def test_a_name_that_fits_nothing_or_two_is_asked_about(mine):
    card = ask(mine, "list.state", name="Gamma", state="parked")
    assert card["kind"] == "choose" and card["about"] == "not_found_listed" and card["own"] is True
    beta = next(o for o in card["options"] if o["label"]["en"] == "Beta pump")
    assert ask(mine, "list.state", **beta["input"])["kind"] == "fields"
    assert ask(mine, "list.state", state="parked")["about"] == "listed"


def test_somebody_changed_the_state_meanwhile(mine):
    card = ask(mine, "list.state", **VALID["list.state"])
    DS.set_state("project:beta", "archived", by="somebody")
    r = push(mine, card)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "fields_changed" and state("project:beta") == "archived"


# ── a new project ────────────────────────────────────────────────────────────

def test_a_new_project_the_same_as_from_the_page(mine):
    r = mine["client"].post("/api/projects", headers=mine["engineer"], json={"title": "From the page", "customer_org": "Generic Org"})
    assert r.status_code in (200, 201), r.text
    card = ask(mine, "project.new", title="From the chat", customer="Generic Org")
    assert rows(card) == {"Name": ("", "From the chat"), "Type": ("", "Motor"), "Customer organisation": ("", "Generic Org")}
    made = PS.get_project(done(mine, card)["project_id"])
    page = next(p for p in PS.list_projects() if p["title"] == "From the page")
    skip = {"id", "title", "created_at", "updated_at", "last_activity", "number"}
    assert {k: v for k, v in PS.get_project(page["id"]).items() if k not in skip} == {k: v for k, v in made.items() if k not in skip}


def test_a_controller_as_a_part_of_another_project(mine):
    card = ask(mine, "project.new", title="Drive board", type="controller", part_of="Beta pump")
    assert rows(card)["Part of"] == ("", "Beta pump") and rows(card)["Type"] == ("", "Controller")
    assert PS.get_project(done(mine, card)["project_id"])["parent_project"] == "beta"


@pytest.mark.parametrize("given, why", [({}, "no_title"), ({"title": "beta  PUMP"}, "project_exists"), ({"title": "X", "type": "rocket"}, "bad_number"), ({"title": "T" * 201}, "too_long")])
def test_a_project_that_is_not_made(mine, given, why):
    assert refused(mine, "project.new", **given) == why


# ── the directory ────────────────────────────────────────────────────────────

def company(name):
    return next((c for c in service.list_companies() if c["legal_name"] == name), None)


def test_a_known_company_is_changed_a_near_one_asked_about_a_new_one_made(mine):
    card = ask(mine, "company.card", company="Generic Machining Ltd", country="de", website="https://example.com")
    assert rows(card)["Country"] == ("", "DE")
    done(mine, card)
    assert company("Generic Machining Ltd")["country"] == "DE"
    near = ask(mine, "company.card", company="Generic Machining", phone="1")
    assert near["kind"] == "choose" and near["about"] == "company" and near["options"][-1]["word"] == "new"
    made = done(mine, ask(mine, "company.card", **near["options"][-1]["input"]))
    assert company("Generic Machining")["id"] == made["item"] and company("Generic Machining")["phone"] == "1"


@pytest.mark.parametrize("given, why", [({}, "nothing_said"), ({"company": "Generic Machining Ltd"}, "nothing_said"), ({"company": "Generic Machining Ltd", "country": "Germany"}, "bad_country"),
                                        ({"company": "id:comp_nobody", "phone": "1"}, "not_in_directory"), ({"company": "New Ltd", "roles": "boss"}, "bad_number")])
def test_a_company_card_that_is_not_written(mine, given, why):
    assert refused(mine, "company.card", **given) == why


def test_bank_data_is_never_taken(mine):
    card = ask(mine, "company.card", company="Generic Machining Ltd", iban="DE02120300000000202051", bank="Generic Bank")
    assert card["kind"] == "refused" and "DE0212" not in repr(service.list_companies())


def test_an_address_of_a_person_is_added_the_known_ones_stay(mine):
    card = ask(mine, "person.card", person="Factory Contact", emails="second@example.com")
    done(mine, card)
    assert len(next(p for p in service.list_people() if p["name"] == "Factory Contact")["emails"]) == 2
    assert refused(mine, "person.card", person="Factory Contact", emails="not an address") == "bad_email"


# ── a ticket ─────────────────────────────────────────────────────────────────

def test_the_state_of_a_ticket(mine):
    card = ask(mine, "ticket.state", ticket="page is empty", state="in_progress")
    assert rows(card) == {"State": ("Open", "In progress")}
    done(mine, card)
    assert ticket_store.list_all()[0]["status"] == "in_progress"
    assert refused(mine, "ticket.state", ticket="page is empty") == "nothing_said"
    assert ask(mine, "ticket.state", state="closed")["about"] == "ticket"


# ── the person's own settings ────────────────────────────────────────────────

def test_the_own_name_and_language(mine):
    card = ask(mine, "my.settings", name="Engineer Two", language="zh-CN")
    assert rows(card) == {"Name": ("Engineer User", "Engineer Two"), "Language": ("", "Chinese")}
    assert done(mine, card)["locale"] == "zh-CN" and U.get_user(ENGINEER)["name"] == "Engineer Two" and AM._language(ENGINEER) == "zh-CN"
    assert refused(mine, "my.settings") == "nothing_said" and refused(mine, "my.settings", name="Engineer Two") == "already_so"


def test_the_daily_summary_of_the_own_places_only(mine):
    from motor_ai_sim.digest import store as digest_store
    PS.mutate_project("beta", lambda p: p["members"].append({"email": ENGINEER, "role": "engineer"}))
    card = ask(mine, "my.settings", digest="off")
    assert card["kind"] == "choose" and card["about"] == "digest" and "Alpha" not in repr(card["options"])
    one = ask(mine, "my.settings", digest="off", which="Beta pump")
    assert [(r["of"]["en"], r["was"]["en"], r["now"]["en"]) for r in one["rows"]] == [("Beta pump", "on", "off")]
    done(mine, one)
    assert digest_store.get_settings("project:beta")["optouts"] == [ENGINEER] and refused(mine, "my.settings", digest="off", which="Beta pump") == "already_so"
    rest = ask(mine, "my.settings", digest="off", which="all")
    assert rest["rows"] and "Beta pump" not in repr(rest["rows"])


# ── the day of the person ────────────────────────────────────────────────────

@pytest.mark.parametrize("ahead, taken", [(0, 0), (1, 1), (-1, -1), (2, 0), (-30, 0)])
def test_the_day_of_the_person_within_one_day(ahead, taken):
    import datetime
    from types import SimpleNamespace
    from motor_ai_sim import assistant_day as D
    now = D.utc()
    D.hear(SimpleNamespace(headers={D.HEADER: (now + datetime.timedelta(days=ahead)).isoformat()}))
    assert D.today() == now + datetime.timedelta(days=taken)
    D.hear(SimpleNamespace(headers={D.HEADER: "tomorrow"}))
    assert D.today() == D.utc()
