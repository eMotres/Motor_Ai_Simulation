"""The admin routes of a production refuse a body that is no order: nothing is removed and nothing breaks."""
from motor_ai_sim.production import store

from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401 - the fixture
from tests.test_production_files import _create

URL = f"/api/admin/production/{DIE}/{CONFIG}"


def test_a_body_without_the_member_list_removes_nobody(prod_env):  # noqa: F811
    _create(prod_env)
    c, h = prod_env["client"], prod_env["admin"]
    before = store.load_file(DIE, CONFIG, "production.json")["members"]
    assert before
    for body in ({}, {"members": None}, {"member": before}, []):
        assert c.put(URL + "/members", headers=h, json=body).status_code == 422, body
        assert store.load_file(DIE, CONFIG, "production.json")["members"] == before
    assert c.put(URL + "/members", headers=h, json={"members": before}).status_code == 200


def test_a_quantity_that_is_no_number_is_named(prod_env):  # noqa: F811
    r = prod_env["client"].post(URL, headers=prod_env["admin"], json={"title": {"en": "Motor"}, "order_quantity": "abc"})
    assert r.status_code == 422 and "order_quantity" in r.text
