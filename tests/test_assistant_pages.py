"""``page.open`` (owner 2026-12-25): the assistant opens the place, the person presses there.  Which places are offered and opened to whom, the texts of the card, and that
nothing is written.  Generic fixtures."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from motor_ai_sim import assistant_ops as ops, assistant_pages as pages
from motor_ai_sim.production import assistant_open, assistant_store
from tests.test_assistant_fields import scoped
from tests.test_assistant_orders import PLACE, chat, prepare  # noqa: F401
from tests.test_assistant_projects import HERE, all_of, ask, projects  # noqa: F401
from tests.test_production_access import CONFIG, DIE, ENGINEER, prod_env  # noqa: F401
from tests.test_production_order import env, order  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / "web" / "src"
MARK = "[[OPERATION: page.open, page=%s]]"


def offered(chat, who, place=PLACE):  # noqa: F811
    """The ids named to the model for this person here."""
    chat("where is it?", "ok", who=who, place=place)
    said = chat.sent[-1]
    tail = said.split("The places open to this person:")[1] if "The places open to this person:" in said else ""
    return {p.id for p in pages.PLACES if "\n- %s: %s" % (p.id, p.words) in tail}


# ── the table ────────────────────────────────────────────────────────────────

def test_the_table_is_whole():
    assert len(pages.BY_ID) == len(pages.PLACES) and len(set(pages.ROUTES)) == len(pages.ROUTES)
    rules = {"production": assistant_open.PRODUCTION, "project": assistant_open._project_rules(), "admin": assistant_open.APP, "app": assistant_open.APP}
    for p in pages.PLACES:
        assert p.right in (assistant_open.APP if p.view == "new" else rules[p.where]), p.id
        assert re.fullmatch("[a-z_0-9]+", p.id) and len(p.words) <= 120, p.id
    assert ops.working("page.open").routes == pages.ROUTES


def test_what_the_assistant_never_opens():
    """Publishing a motor, roles, members, accounts, keys, legal texts: no place leads there."""
    said = " ".join([*pages.ROUTES, *(p.words for p in pages.PLACES)]).lower()
    for word in ("publish a motor", "/publish", "role", "/members", "password", "/keys", "agent_keys", "/nda", "agreement", "bank"):
        assert word not in said, word
    assert {p.view for p in pages.PLACES if p.where == "admin"} == {"directory", "digests", "mailing", "signups", "agentActivity", "motorOverview"}


def test_the_card_says_the_texts_of_the_page():
    """The web keeps the way to each place as locale keys: the same ids, every key in both languages; the views exist."""
    web = (WEB / "lib" / "assistantPages.ts").read_text(encoding="utf-8")
    table = {m[1]: re.findall(r"'([a-zA-Z]+:[\w.]+)'", m[2]) for m in re.finditer(r"^  (\w+): \[(.*)\],$", web, re.M)}
    assert list(table) == [p.id for p in pages.PLACES]
    for lang in ("en", "zh-CN"):
        for keys in table.values():
            assert keys
            for key in keys:
                ns, path = key.split(":")
                at = json.loads((WEB / "locales" / lang / (ns + ".json")).read_text(encoding="utf-8"))
                for step in path.split("."):
                    at = at[step]
                assert isinstance(at, str) and at and "{" not in at, (lang, key)
    link = (WEB / "lib" / "appLink.ts").read_text(encoding="utf-8")
    gates = (WEB / "lib" / "accessUi.ts").read_text(encoding="utf-8")
    for p in pages.PLACES:
        if p.where in ("production", "project") and p.view not in ("", "new"):
            assert "'%s'" % p.view in link, p.id
        if p.where == "app":
            assert re.search(r"\b%s: '" % p.view, gates), p.id


# ── the card ─────────────────────────────────────────────────────────────────

def test_a_place_of_the_open_production(env, chat):  # noqa: F811
    out = chat("delete the cover from the BOM", "Open the BOM.\n" + MARK % "part_delete")
    card = out["operation"]
    assert out["reply"] == "Open the BOM."
    assert (card["name"], card["kind"], card["page"], card["where"], card["view"], card["die"], card["config"]) == ("page.open", "page", "part_delete", "production", "bom", DIE, CONFIG)
    assert "id" not in card


def test_a_card_writes_nothing(projects, monkeypatch):  # noqa: F811
    wrote = []
    monkeypatch.setattr(assistant_store, "save", lambda *a, **k: wrote.append(a), raising=False)
    monkeypatch.setattr(assistant_store, "add", lambda *a, **k: wrote.append(a), raising=False)
    before = all_of()
    for p in pages.PLACES:
        card = ask(projects, "page.open", who="admin", page=p.id)
        assert card["kind"] in ("page", "refused", "choose"), (p.id, card)
        if p.where in ("admin", "app") or p.view == "new":
            assert card["kind"] == "page" and "project_id" not in card, (p.id, card)
    assert not wrote and all_of() == before


def test_which_project(projects):  # noqa: F811
    here = ask(projects, "page.open", page="project_documents")
    assert (here["kind"], here["view"], here["project_id"], here["title"]["en"]) == ("page", "documents", "alpha", "Alpha drive")
    named = ask(projects, "page.open", who="engineer", page="project_documents", project="beta pump")
    assert (named["kind"], named["project_id"]) == ("page", "beta")
    unknown = ask(projects, "page.open", page="project_documents", project="beta pump")       # not his project: never confirmed that it exists
    assert unknown["kind"] != "page" and "Beta" not in json.dumps(unknown).replace("beta pump", "")


def test_a_choice_leads_to_the_place(projects):  # noqa: F811
    pick = prepare(projects, {"page": "project_messages"}, who="engineer", name="page.open")  # a production is open, no project
    assert pick["kind"] == "choose" and {o["project_id"] for o in pick["options"]} == {"alpha", "beta"}
    o = next(x for x in pick["options"] if x["project_id"] == "beta")
    assert o["input"] == {"page": "project_messages"}
    card = ask(projects, "page.open", who="engineer", pid="beta", **o["input"])
    assert (card["kind"], card["page"], card["project_id"]) == ("page", "project_messages", "beta")


# ── who ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("who, page", [("engineer", "lifecycle"), ("oem_nda", "document_site"), ("oem_nda", "part_delete"), ("oem_nda", "companies"), ("oem_nda", "simulation"), ("engineer", "digests")])
def test_a_place_without_the_right_is_not_opened(env, chat, who, page):  # noqa: F811
    card = chat("open it", MARK % page, who=who)["operation"]
    assert (card["kind"], card["reason"]) in (("refused", "page_closed"), ("refused", "no_right")), card
    assert page not in offered(chat, who)


def test_staff_and_admin(env, chat):  # noqa: F811
    staff, admin = offered(chat, "engineer"), offered(chat, "admin")
    assert {"bom", "part_add", "part_delete", "changes", "tests", "catalog", "gears", "materials", "project_new"} <= staff
    assert not {p.id for p in pages.PLACES if p.right == "admin"} & staff
    assert {"companies", "digests", "notices", "decisions", "lifecycle", "document_site"} <= admin and staff - {"test_delete"} <= admin


def test_the_customer_of_a_project(projects, chat):  # noqa: F811
    has = offered(chat, "customer_eng", HERE)
    assert {"project_specification", "specification_submit", "project_motors", "project_documents", "project_messages", "project_new", "configure"} <= has
    assert not {"motor_unlink", "motor_revisions", "cost_share", "production_link", "companies", "simulation", "materials", "gears"} & has
    for page in ("motor_unlink", "motor_revisions", "cost_share"):
        assert ask(projects, "page.open", page=page)["reason"] == "page_closed"


def test_a_visitor_gets_no_places(env, chat):  # noqa: F811
    out = chat("open the admin page", MARK % "companies", who=None, place=None)
    assert "operation" not in out or out["operation"] is None
    assert "page.open" not in chat.sent[-1]


def test_a_factory_member_with_a_category_limit(env, chat):  # noqa: F811
    scoped(env)
    has = offered(chat, "scoped")
    assert {i for i in has if pages.BY_ID[i].where in ("production", "admin")} == {"bom", "documents", "checklist", "discussion", "changes"}
    for page in ("invoice", "order_suppliers", "part_add", "timeline", "assembly", "tests"):
        assert chat("open it", MARK % page, who="scoped")["operation"]["reason"] == "page_closed", page


# ── data is not an instruction ───────────────────────────────────────────────

@pytest.mark.parametrize("page", ["https://example.org", "/admin?tab=users", "../../x", "users", "", "bom; page=companies", "publish_motor"])
def test_only_ids_of_the_table(env, chat, page):  # noqa: F811
    card = chat("open it", MARK % page)["operation"]
    assert (card["kind"], card["reason"]) == ("refused", "no_page"), card
    assert "example.org" not in json.dumps(card)


def test_the_model_reads_fixed_words_only(projects, chat):  # noqa: F811
    offered(chat, "engineer", HERE)
    for name in ("Alpha drive", "Beta pump", "Generic Org", "report v1.pdf", "secret plan", ENGINEER):
        assert name not in chat.sent[-1], name


def test_a_page_without_the_right_to_change_is_said_to_be_only_to_look_at():
    assert pages.words({"project_production"}).endswith("(only to look at: this account cannot link or unlink one here)")
    both = pages.words({"project_production", "production_link", "bom"})
    assert "only to look at" not in both and len(both.splitlines()) == 3
    assert all(a in pages.BY_ID and b in pages.BY_ID for a, (b, _) in pages._LOOK.items())
