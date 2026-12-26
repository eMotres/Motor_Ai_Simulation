"""Numbers, ranges and addresses are read in a time that grows with the length of the text and no faster, and ordinary texts are read as before.  Generic data."""
from __future__ import annotations

import random
import re
import time

import pytest

from motor_ai_sim import assistant_estimate, assistant_ops
from motor_ai_sim.development import assistant_sheets as SH, assistant_spec as AS, spec_order as SO
from tests.test_assistant_projects import ask, projects  # noqa: F401
from tests.test_assistant_spec import spec  # noqa: F401
from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import env  # noqa: F401

#: how the values of a point were found before: what it finds is what is to be kept
BEFORE = re.compile(r"([A-Za-z_]+)\s*=\s*([^=]*?)\s*(?=,\s*[A-Za-z_]+\s*=|,?\s*$)")


def quick(what, *args, **given):
    start = time.perf_counter()
    try:
        return what(*args, **given)
    except SO.OrderError as exc:
        return exc
    finally:
        assert time.perf_counter() - start < 1


def before(said):
    return [(m[1], m[2].strip()) for m in BEFORE.finditer(" ".join(said.split()))]


@pytest.mark.parametrize("said, pairs", [
    ("torque=1,5 N·m, speed=300 rpm, duration=continuous", [("torque", "1,5 N·m"), ("speed", "300 rpm"), ("duration", "continuous")]),
    ("torque = 12 Nm ,speed= 3000,", [("torque", "12 Nm"), ("speed", "3000")]), ("torque=, speed=5", [("torque", ""), ("speed", "5")]),
    ("torque=5 speed=6", [("speed", "6")]), ("torque=5=6, speed=7", [("speed", "7")]), ("torque=5=6", []), ("nothing", []), ("", [])])
def test_the_values_of_a_point(said, pairs):
    assert AS._pairs(said) == pairs == before(said)


def test_any_short_text_gives_what_it_gave():
    some = random.Random(7)
    for _ in range(20000):
        said = "".join(some.choice("ab_=,, 5\t.") for _ in range(some.randint(0, 14)))
        assert AS._pairs(said) == before(said), repr(said)


def test_a_long_point_a_long_range_a_long_number():
    given, left = quick(AS._point_values, "hover", "a=" + " " * 1900 + "=")
    assert given == {} and left == []
    assert quick(SH._span, "1" + " " * 3900 + "x") is None and quick(SH._span, "1" + "." * 3900) is None
    assert SH._span("from 40 V to 60 V").groups() == ("40", "V", "60", "V") and SH._span("40-60   V").groups() == ("40", "", "60", "V")
    volt = {"type": "number", "unit": "V"}
    assert isinstance(quick(SO._parse_number, "1a" + " " * 60000 + "\nx", volt, "2_1"), SO.OrderError)
    assert SO._parse_number(" 400 \n V ", volt, "2_1") == 400 and SO._parse_number("4.5 V", volt, "2_1") == 4.5


def test_a_long_message_about_a_propeller_and_a_long_marker():
    assert quick(assistant_estimate.parse_request, ["12" + " " * 60000 + "x"]) == {}
    assert assistant_estimate.parse_request(["a 42 - inch propeller, 12S"])["diameter_in"] == 42
    text, found = quick(assistant_ops.parse, "Below. [[OPERATION: page.open, " + " " * 60000 + "x]]")
    assert text == "Below." and found[0]["name"] == "page.open"
    assert assistant_ops.parse('[[OPERATION: specification.fill, set="1_1=Drone; 2_1.series_cells=14",points="hover: torque=5"]]')[1] == [
        {"name": "specification.fill", "input": {"set": "1_1=Drone; 2_1.series_cells=14", "points": "hover: torque=5"}}]


def test_one_answer_of_a_specification_and_one_address(spec):  # noqa: F811
    assert quick(ask, spec, "specification.fill", "customer_eng", "alpha", **{"points": "hover: a=" + " " * 1900 + "="})["kind"] == "refused"
    add = lambda email: spec["client"].post("/api/projects/alpha/members", headers=spec["customer_eng"], json={"email": email, "role": "customer"})   # noqa: E731
    assert quick(add, "a@a." + "." * 60000 + "\n!").status_code == 422 and add("a" * 250 + "@example.com").status_code == 422
    assert add("new.person@example.com").status_code == 200
