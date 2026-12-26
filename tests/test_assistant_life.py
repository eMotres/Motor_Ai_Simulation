"""The assistant sets the state of a remark and enters a test of the motor (owner 2026-12-25).  Generic fixtures only."""
from __future__ import annotations

import pytest

from motor_ai_sim.motor_tests import store as TS
from motor_ai_sim.production import remarks, store
from tests.test_assistant_boards import audit, press
from tests.test_assistant_fields import fill, saved, scoped, shown
from tests.test_assistant_orders import chat, prepare  # noqa: F401
from tests.test_production_access import CONFIG, DIE, ENGINEER, prod_env  # noqa: F401
from tests.test_production_order import URL, env, order  # noqa: F401
from tests.utc_day import day, one_day  # noqa: F401


@pytest.fixture(autouse=True)
def own_tests(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_MOTOR_TESTS_ROOT", str(tmp_path / "motor_tests"))


def remark(env, words, who="oem_nda"):  # noqa: F811
    th = env["client"].post(f"{URL}/threads", headers=env["admin"], json={}).json()
    r = env["client"].post(f"{URL}/threads/{th['id']}/messages", headers=env[who], json={"text": {"en": words, "zh": "", "src_lang": "en"}, "src_lang": "en"})
    assert r.status_code in (200, 201), r.text
    return next(m for m in reversed(r.json()["messages"]) if remarks.is_remark(m))


def now(mid):
    return next(m for t in store.load_file(DIE, CONFIG, "threads.json")["threads"] for m in t["messages"] if m["id"] == mid)


def refused(env, op, who="engineer", **given):  # noqa: F811
    card = fill(env, op, who, **given)
    assert card["kind"] == "refused", card
    return card["reason"]


# ── a remark ─────────────────────────────────────────────────────────────────

def test_a_remark_by_its_number_one_press_writes_once(env):  # noqa: F811
    m = remark(env, "The radius is too small")
    card = fill(env, "remark.state", number=m["number"], state="fixed")
    assert list(shown(card).values()) == [("Open", "Fixed")] and "radius" in card["rows"][0]["of"]["en"] and "state" not in now(m["id"])
    assert saved(env, card)["tab"] == "discussion" and remarks.state_of(now(m["id"])) == "fixed"
    lines = len(audit("by the assistant for %s" % ENGINEER))
    assert lines == 2 and press(env, card).status_code == 200 and len(audit("by the assistant for %s" % ENGINEER)) == 2        # the state and its line in the discussion


def test_no_number_or_a_wrong_one_is_asked_about(env):  # noqa: F811
    one, two = remark(env, "First point"), remark(env, "Second point")
    card = fill(env, "remark.state", state="answered")
    assert card["kind"] == "choose" and card["about"] == "remark" and len(card["options"]) == 2
    assert fill(env, "remark.state", state="answered", number="99")["about"] == "not_found_remark"
    saved(env, fill(env, "remark.state", **card["options"][0]["input"]))
    assert sorted(remarks.state_of(now(m["id"])) for m in (one, two)) == ["answered", "open"]


def test_what_is_not_written_about_a_remark(env):  # noqa: F811
    assert refused(env, "remark.state", state="fixed") == "no_remarks"
    m = remark(env, "A point")
    assert refused(env, "remark.state", number=m["number"]) == "nothing_said"
    assert refused(env, "remark.state", number=m["number"], state="rejected") == "reject_on_page"
    assert refused(env, "remark.state", number=m["number"], state="answered", revision="A") == "revision_only_fixed"
    assert refused(env, "remark.state", number=m["number"], state="fixed", revision="Z9") == "no_revision"
    assert refused(env, "remark.state", number=m["number"], state="open") == "already_so"
    assert refused(env, "remark.state", "oem_nda", number=m["number"], state="fixed") == "no_right"


def test_the_remark_changed_meanwhile(env):  # noqa: F811
    m = remark(env, "A point")
    card, other = (prepare(env, {"number": str(m["number"]), "state": s}, sid=s, name="remark.state") for s in ("fixed", "answered"))
    saved(env, other)
    r = press(env, card)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "fields_changed" and remarks.state_of(now(m["id"])) == "answered"


# ── a test ───────────────────────────────────────────────────────────────────

def tests_of():
    return TS.load(DIE, CONFIG)["tests"]


def test_a_test_with_its_units(env):  # noqa: F811
    card = fill(env, "test.add", title="Bench 1", resistance="1-2 = 0.0352 Ohm; 2-3 = 35,1 mΩ", temperature="22", inductance="1-2 = 0.1 mH", insulation="500 V = > 1 GΩ", hipot="1000 V = 0.2 mA",
                surge="1200 V = ok", weight="1.25 kg", dimensions="outer diameter = 80.02 mm", cogging="12 mN·m", instrument="LCR meter", on="yesterday")
    rows = shown(card)
    assert rows[("1-2", "Resistance")][1] == "35.2 mΩ" and rows[("2-3", "Resistance")][1] == "35.1 mΩ" and rows[("1-2", "Inductance")][1] == "100 µH"
    assert rows[("500 V", "Insulation resistance")][1] == ">1000 MΩ" and rows[("motor", "Weight")][1] == "1250 g" and rows[(None, "Cogging peak to peak")][1] == "0.012 N·m"
    assert rows[(None, "Date of the test")][1] == day(-1) and not tests_of()
    assert saved(env, card)["tab"] == "tests"
    kept = tests_of()
    assert len(kept) == 1 and "35.2" in str(kept[0]) and press(env, card).status_code == 200 and len(tests_of()) == 1


@pytest.mark.parametrize("given, why", [
    ({}, "no_measurement"), ({"note": "looks good"}, "no_measurement"), ({"resistance": "35.2"}, "no_unit"), ({"resistance": "35.2 MΩ"}, "bad_number"), ({"weight": "heavy"}, "bad_number"),
    ({"weight": "3 mm"}, "bad_number"), ({"resistance": "first = 3 mΩ; phase to phase = 4 mΩ"}, "bad_number"), ({"surge": "1200 V = maybe"}, "bad_number"), ({"dimensions": "20 mm"}, "bad_number")])
def test_a_test_that_is_not_entered(env, given, why):  # noqa: F811
    assert refused(env, "test.add", **given) == why and not tests_of()


def test_a_member_with_a_category_limit_enters_nothing(env, chat):  # noqa: F811
    m = remark(env, "A point")
    scoped(env)
    for op, words in (("test.add", 'weight="1 kg"'), ("remark.state", 'number="%s", state="fixed"' % m["number"])):
        assert chat("enter it", "Below. [[OPERATION: %s, %s]]" % (op, words), who="scoped")["operation"]["reason"] == "no_right" and "### %s" % op not in chat.sent[-1]
    assert not tests_of() and "state" not in now(m["id"])
