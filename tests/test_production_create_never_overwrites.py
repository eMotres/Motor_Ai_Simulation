"""Creating a production never overwrites one (2026-12-17): POST /api/admin/production/{die}/{config} wrote a fresh production.json and EMPTY
parts / BOM / costs / process / documents / threads / proposals / revisions, so on an existing production it erased everything.  Now 409 and
every file stays byte-identical; there is no force flag.  The package import refuses the same way.  Synthetic data only."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import store

from tests.test_production_access import CONFIG, DIE, OEM_NDA, prod_env  # noqa: F401 - the fixture

BODY = {"title": {"en": "T", "zh": "T", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}}, "order_quantity": 5,
        "members": [{"email": OEM_NDA, "role": "oem"}]}


def _snapshot():
    root = store.path_for(DIE, CONFIG)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_creating_an_existing_production_is_refused_and_changes_nothing(prod_env):  # noqa: F811
    c, admin = prod_env["client"], prod_env["admin"]
    assert c.post(f"/api/admin/production/{DIE}/{CONFIG}", headers=admin, json=BODY).status_code == 200
    store.save_file(DIE, CONFIG, "parts.json", {"parts": [{"id": "pt_a", "name": {"en": "A", "zh": "A"}, "kind": "made"}]})
    store.save_file(DIE, CONFIG, "bom.json", {"rows": [{"part_id": "pt_a", "qty_per_motor": 2}]})
    store.save_file(DIE, CONFIG, "orders.json", {"orders": [{"id": "ord_1", "number": "PO-1", "status": "draft", "lines": [{"part_id": "pt_a", "qty": 2}]}]})
    store.save_file(DIE, CONFIG, "documents.json", {"documents": [{"file_id": "f1", "name": "drawing.pdf"}]})
    before = _snapshot()
    r = c.post(f"/api/admin/production/{DIE}/{CONFIG}", headers=admin, json={**BODY, "title": {"en": "New", "zh": "New", "src_lang": "en"}})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "production_exists"
    assert _snapshot() == before                                     # byte-identical: parts, BOM, order, documents, production.json


def test_the_package_import_never_overwrites_a_production(prod_env, tmp_path):  # noqa: F811
    from motor_ai_sim.production import import_package as IP
    c, admin = prod_env["client"], prod_env["admin"]
    assert c.post(f"/api/admin/production/{DIE}/{CONFIG}", headers=admin, json=BODY).status_code == 200
    src = (store.path_for(DIE, CONFIG) / "production.json").read_bytes()
    pkg = tmp_path / "pkg.docx"
    pkg.write_bytes(b"x")
    with pytest.raises(ValueError, match="already exists"):
        IP.import_package(pkg, DIE, CONFIG)
    assert (store.path_for(DIE, CONFIG) / "production.json").read_bytes() == src
