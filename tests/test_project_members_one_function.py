"""One function says who is in a project (``development/members.py``): the answers are those of the code before it, and no other place reads the list."""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

import pytest

from motor_ai_sim import auth, platform_agreement, project_auto_archive, users
from motor_ai_sim.development import MEMBER_ROLES, access, grant_cleanup, members, motors, routes, spec_assistant, timeline_routes
from motor_ai_sim.digest import build
from motor_ai_sim.regions import migrate

SRC = Path(members.__file__).resolve().parents[1]

ACCOUNTS = {"admin@example.com": "admin", "engineer@example.com": "engineer", "maker@example.com": "oem", "ann@example.com": "user", "bob@example.com": "user",
            "cy@example.com": "customer", "gone@example.com": "user", "robot@example.com": "user"}


def _account(email):
    key = str(email or "").strip().lower()
    return {"email": key, "role": ACCOUNTS[key], **({"disabled": True} if key.startswith("gone") else {}), **({"kind": "agent"} if key.startswith("robot") else {})} if key in ACCOUNTS else None


def _projects():
    rows = [{"email": e, "role": MEMBER_ROLES[i % 3], **({"sees_prices": True} if i % 2 else {})} for i, e in enumerate(ACCOUNTS)]
    yield {"id": "empty", "members": []}
    yield {"id": "none"}
    yield {"id": "null", "members": None}
    yield {"id": "all", "members": rows}
    yield {"id": "case", "members": [{"email": " Ann@Example.com ", "role": "owner"}, "not a row", {"role": "customer"}, {"email": "nobody@example.com", "role": "engineer", "sees_prices": True}]}
    yield {"id": "twice", "members": [{"email": "bob@example.com", "role": "customer"}, {"email": "bob@example.com", "role": "owner"}]}
    for role in MEMBER_ROLES:
        for marked in (False, True, "yes"):
            yield {"id": f"{role}-{marked}".lower(), "members": [{"email": e, "role": role, "sees_prices": marked} for e in ("ann@example.com", "maker@example.com", "gone@example.com")]}


# ── the code before 2026-12-26, word for word but for ``or []`` where the list may be null ──

def _old_membership(email, project):
    email = email.strip().lower()
    for member in project.get("members") or []:
        if isinstance(member, dict) and str(member.get("email") or "").strip().lower() == email:
            return member.get("role")
    return None


def _old_sees_prices(user, project):
    role = str(user.get("role") or "").lower()
    if role == "oem":
        return False
    if role in ("admin", "engineer"):
        return True
    email = str(user.get("email") or "").strip().lower()
    for member in project.get("members") or []:
        if isinstance(member, dict) and str(member.get("email") or "").strip().lower() == email:
            return access.holds_price_grant(member)
    return False


def _old_customers(project):
    result = set()
    for member in project.get("members") or []:
        if not isinstance(member, dict) or member.get("role") not in ("customer", "engineer", "owner"):
            continue
        email = str(member.get("email") or "").strip().lower()
        account = users.get_user(email) if email else None
        if account and not account.get("disabled"):
            result.add(email)
    return result


def _old_granting(project):
    return {str(m.get("email") or "").strip().lower() for m in project.get("members") or []
            if isinstance(m, dict) and m.get("role") in ("customer", "engineer", "owner") and str(m.get("email") or "").strip()}


def _old_people(record):
    return [(str(m["email"]).strip().lower(), str(m.get("role") or "")) for m in record.get("members") or [] if isinstance(m, dict) and str(m.get("email") or "").strip()]


@pytest.fixture
def accounts(monkeypatch):
    monkeypatch.setattr(users, "get_user", _account)


@pytest.mark.parametrize("project", list(_projects()), ids=lambda p: p["id"])
def test_every_right_is_the_one_it_was(accounts, project):
    for email in [*ACCOUNTS, "stranger@example.com", "nobody@example.com", ""]:
        user, role = {"email": email, "role": ACCOUNTS.get(email, "user")}, _old_membership(email, project)
        staff = user["role"] in ("admin", "engineer")
        assert access.membership(email, project) == role
        assert access.can_view(user, project) == (staff or role is not None)
        assert access.can_edit_spec(user, project) == (user["role"] == "admin" or role == "owner")
        assert access.sees_prices(user, project) == _old_sees_prices(user, project)
        assert access.can_manage_prices(user, project) == (user["role"] != "oem" and (staff or role == "owner"))
        account = _account(email)
        assert access.sees_prices_email(email, project) == bool(account and not account.get("disabled") and _old_sees_prices({"email": email, "role": account["role"]}, project))
        token = auth._AGENT_USER.set({"email": email})
        try:
            assert not access.sees_prices(user, project) and not access.can_manage_prices(user, project)
        finally:
            auth._AGENT_USER.reset(token)
    assert motors._customers(project) == _old_customers(project) and grant_cleanup._granting_members(project) == _old_granting(project)


@pytest.mark.parametrize("project", list(_projects()), ids=lambda p: p["id"])
def test_everybody_who_was_told_is_told(accounts, monkeypatch, project):
    people = [e for e, _role in _old_people(project)]
    for message in ({}, {"staff_only": True}, {"price_restricted": True}, {"staff_only": True, "price_restricted": True}):
        assert routes.notification_recipients(project, message) == [
            e for e in people if not (message.get("staff_only") and not access.is_staff_email(e)) and not (message.get("price_restricted") and not access.sees_prices_email(e, project))]
    group = build.project_group(project)
    assert group.members == _old_people(project) and group.price_emails == frozenset(e for e in people if access.sees_prices_email(e, project))
    assert group.staff_emails == frozenset(e for e in people if access.is_staff_email(e))
    monkeypatch.setattr("motor_ai_sim.account_rights.former_members", lambda doc: [])
    for doc in (project, {**project, "die": "D", "config": "C"}):
        assert platform_agreement._took_part(doc) == [m for m in project.get("members") or [] if isinstance(m, dict)]
    monkeypatch.setattr(project_auto_archive, "is_customer", lambda e: True)
    owners = [str(m.get("email") or "").strip().lower() for m in project.get("members") or [] if isinstance(m, dict) and m.get("role") == "owner"]
    assert project_auto_archive.customer_owners(project) == list(dict.fromkeys(e for e in owners if e))
    assert migrate._other_members(project, "ann@example.com", {"admin@example.com"}) == [e for e in dict.fromkeys(people) if e not in ("ann@example.com", "admin@example.com")]


def test_a_role_that_opens_less_opens_nothing_yet(accounts):
    """The place for a narrower role: a row with a role outside ``members.ROLES`` lets nobody into the project, its parts of the specification or its motors."""
    project = {"id": "p1", "members": [{"email": "ann@example.com", "role": "guest"}]}
    user = {"email": "ann@example.com", "role": "user"}
    assert members.ROLES == ("customer", "engineer", "owner") and access.membership("ann@example.com", project) == "guest"
    assert not access.takes_part("ann@example.com", project) and not access.can_view(user, project) and not access.can_edit_spec(user, project)
    assert not access.sees_prices(user, project) and not access.can_manage_prices(user, project)
    assert not motors._customers(project) and not grant_cleanup._granting_members(project)


# ── no other place reads the list ──

STORED_ROWS = "changes or indexes the stored rows of a project"
PRODUCTION = "the list of a production, not of a project"
READERS = {
    "development/members.py": {"own"},
    "development/store.py": {"create_project", "rebuild_membership_index"},                     # STORED_ROWS, and so the next three
    "development/models.py": {"project_record"},
    "development/routes.py": {"_apply_member", "_undo_member_change", "add_member", "remove_member", "set_member_sees_prices"},
    "account_rights.py": {"_end_productions", "_end_projects", "_former_in", "_leave_project", "_productions", "_projects", "former_members"},
    "platform_agreement.py": {"_took_part"},                                                    # projects AND productions; to be moved when the owner opens that file
    "digest/build.py": {"production_group"},                                                    # PRODUCTION from here on
    "digest/collect.py": {"collect_production"},
    "directory/service.py": {"get_company_productions"},
    "production/admin_routes.py": {"_members_without_nda", "admin_add_member", "admin_create", "admin_remove_member", "admin_scope_preview", "admin_set_members", "rights_migration"},
    "production/confirmations.py": {"update_settings"},
    "production/models.py": {"is_member", "member_rights", "normalize_production"},
    "production/order.py": {"tied_company_ids"},
    "production/order_place.py": {"readers"},
    "production/order_quotes.py": {"recipients", "supplier_keys"},
    "production/order_send.py": {"default_cc"},
    "production/revision_alert.py": {"recipients"},
    "production/routes.py": {"set_member_rights"},
    "production/scope.py": {"header", "json_key", "label_for", "member_categories", "member_company"},
}


def _reads(tree):
    """The outer functions that take ``members`` out of a record: x["members"], x.get("members"), f(x, "members"), for key in ("members", ...)."""
    def word(node):
        return isinstance(node, ast.Constant) and node.value == "members"

    def walk(node, name):
        for child in ast.iter_child_nodes(node):
            inside = child.name if not name and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else name
            if isinstance(child, ast.Subscript):
                hit = isinstance(child.ctx, ast.Load) and word(child.slice)
            elif isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                hit = child.func.attr in ("get", "pop", "setdefault") and bool(child.args) and word(child.args[0])
            elif isinstance(child, ast.Call):
                hit = any(word(a) for a in child.args)
            else:
                hit = isinstance(child, (ast.For, ast.comprehension)) and any(word(x) for x in ast.walk(child.iter))
            if hit:
                yield inside
            yield from walk(child, inside)
    return set(walk(tree, ""))


def test_nothing_else_reads_the_members_of_a_project():
    found = defaultdict(set)
    for path in sorted(SRC.rglob("*.py")):
        names = _reads(ast.parse(path.read_bytes()))
        if names:
            found[path.relative_to(SRC).as_posix()] = names
    new = {f"{path}: {name or 'module'}" for path, names in found.items() for name in names - READERS.get(path, set())}
    assert not new, (f"{sorted(new)} read \"members\" directly.  The members of a PROJECT come from motor_ai_sim.development.members: effective() for rights, own() for the stored rows, "
                     f"entry() for one person.  Only when it {STORED_ROWS}, or it is {PRODUCTION}: add the function to READERS in this test.")
    gone = {f"{path}: {name}" for path, names in READERS.items() for name in names - found.get(path, set())}
    assert not gone, f"{sorted(gone)} read it no longer: take them out of READERS"


def test_the_guard_sees_each_way_of_reading():
    for text in ('p["members"]', 'p.get("members", [])', '_mine(p, "members", e)', '[p[k] for k in ("members", "pending_invites")]'):
        assert _reads(ast.parse(f"def f(p, e):\n    return {text}\n")) == {"f"}, text
    assert not _reads(ast.parse('def f(p):\n    p["members"] = []\n    return {"members": 1}\n'))
