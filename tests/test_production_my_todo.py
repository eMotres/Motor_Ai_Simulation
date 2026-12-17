"""GET /api/production/my-todo (production/todo.py, owner 2026-12-17): what waits for a factory member over his productions, one row per
thing to do with the tab that does it.  Counts and numbers only; a closed production lists only its NDA row; only oem members get rows."""
from __future__ import annotations

from motor_ai_sim.production import offers_routes, scope, store, unread

from tests.test_production_access import CONFIG, DIE, ENGINEER, OEM_NDA, OEM_NO_NDA, prod_env  # noqa: F401 - the fixture


def _create(prod_env):  # noqa: F811
    body = {"title": {"en": "T", "zh": "T", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}}, "order_quantity": 5,
            "members": [{"email": ENGINEER, "role": "engineer"}, {"email": OEM_NDA, "role": "oem"}, {"email": OEM_NO_NDA, "role": "oem"}]}
    assert prod_env["client"].post(f"/api/admin/production/{DIE}/{CONFIG}", headers=prod_env["admin"], json=body).status_code == 200


def _rows(prod_env, who):  # noqa: F811
    res = prod_env["client"].get("/api/production/my-todo", headers=prod_env[who])
    assert res.status_code == 200, res.text
    return res.json()["rows"]


def test_without_nda_only_the_nda_row(prod_env, monkeypatch):  # noqa: F811
    _create(prod_env)
    monkeypatch.setattr(unread, "production_count", lambda *a, **k: 9)       # would be listed if the production were open
    rows = _rows(prod_env, "oem_no_nda")
    assert [(r["kind"], r["die"], r["config"], r["tab"]) for r in rows] == [("nda", DIE, CONFIG, None)]


def test_open_production_lists_revision_and_messages(prod_env, monkeypatch):  # noqa: F811
    _create(prod_env)
    store.save_file(DIE, CONFIG, "revisions.json", {"revisions": [
        {"number": "1.1", "date": "2026-12-01T00:00:00Z", "acknowledgements": [{"email": OEM_NDA}]},
        {"number": "1.2", "date": "2026-12-02T00:00:00Z", "acknowledgements": []}]})
    monkeypatch.setattr(unread, "production_count", lambda *a, **k: 2)
    rows = _rows(prod_env, "oem_nda")
    assert [(r["kind"], r.get("number"), r.get("count"), r["tab"]) for r in rows] == [("revision", "1.2", None, "changes"), ("messages", None, 2, "discussion")]
    assert not any("price" in k for r in rows for k in r)                       # counts and numbers only


def test_scoped_supplier_gets_his_waiting_orders(prod_env, monkeypatch):  # noqa: F811
    _create(prod_env)
    monkeypatch.setattr(scope, "member_categories", lambda email, rec: frozenset({"magnets"}) if email == OEM_NDA else None)
    monkeypatch.setattr(offers_routes, "supplier_orders", lambda die, config, rec, email, today=None: [
        {"id": "o1", "number": "PO-1", "unpriced": 2, "pending": 1}, {"id": "o2", "number": "PO-2", "unpriced": 0, "pending": 0}])

    class _Sc:
        def threads(self, ts):
            return [{"unread": 0}]
    monkeypatch.setattr(scope, "for_member", lambda *a, **k: _Sc())
    rows = _rows(prod_env, "oem_nda")
    assert [(r["kind"], r.get("number"), r.get("lines"), r["tab"]) for r in rows] == [("prices", "PO-1", 3, "quotes")]


def test_staff_get_no_rows(prod_env, monkeypatch):  # noqa: F811
    _create(prod_env)
    monkeypatch.setattr(unread, "production_count", lambda *a, **k: 4)
    assert _rows(prod_env, "engineer") == []
    assert _rows(prod_env, "admin") == []
