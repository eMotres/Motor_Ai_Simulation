"""A translation is a paid answer of a model: one request of the assistant asks for a limited number, the same words once, and a person outside the staff has a number
for the day.  Generic data; the translator is a function here."""
from __future__ import annotations

import time

import pytest

from motor_ai_sim.production import assistant_words as W, translate as T
from motor_ai_sim.routes import support
from tests.test_assistant_fields import fill
from tests.test_assistant_projects import ask, projects  # noqa: F401
from tests.test_assistant_spec import spec  # noqa: F401
from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import CUSTOMER_ENG, env  # noqa: F401

FILL = "specification.fill"


@pytest.fixture()
def asked(monkeypatch):
    out = []

    def translate(text, src, tgt, http_post=None):
        out.append(text)
        return "Word %s" % len(out)
    monkeypatch.setattr(T, "translate_text", translate)
    return out


def names(first, count):
    """So many different names of points, two Russian letters each; no values, so nothing else is asked about them."""
    return ";".join(chr(0x430 + i // 32) + chr(0x430 + i % 32) + ":a" for i in range(first, first + count))


def test_one_request(spec, asked):  # noqa: F811
    card = ask(spec, FILL, "admin", points=names(0, W.MAX_REQUEST + 60))
    assert (card["kind"], card["reason"]) == ("refused", "no_translation") and len(asked) == W.MAX_REQUEST
    asked.clear()
    ask(spec, FILL, points="зависание: a; зависание: b; зависание: c")
    assert asked == ["зависание"]


def test_the_day_of_a_person(spec, asked):  # noqa: F811
    for i in range(W.MAX_DAY // 25):
        ask(spec, FILL, points=names(25 * i, 25))
    assert len(asked) == W.MAX_DAY
    card = ask(spec, FILL, points=names(500, 1))
    assert (card["kind"], card["reason"]) == ("refused", "no_translation") and len(asked) == W.MAX_DAY
    assert ask(spec, FILL, set="1_1=Pump station")["kind"] == "fields"                                    # what needs no translation goes on
    assert support._charge_account(CUSTOMER_ENG)                                                          # the messages of the chat are counted apart
    assert support.charge_day(CUSTOMER_ENG, "translations", W.MAX_DAY, 1, time.time() + 86400)            # tomorrow
    ask(spec, FILL, "admin", points=names(0, 25))
    assert len(asked) == W.MAX_DAY + 25                                                                   # the staff has no day


def test_both_languages_of_a_new_part_are_counted(env, asked, monkeypatch):  # noqa: F811
    monkeypatch.setattr(W, "MAX_REQUEST", 3)
    given = {"name": "шайба", "material": "сталь", "coating": "цинк", "kind": "purchased"}
    assert fill(env, "part.add", **given)["reason"] == "no_translation" and asked == []                   # counted before the first one is asked
    monkeypatch.setattr(W, "MAX_REQUEST", 6)
    assert fill(env, "part.add", **given)["kind"] == "fields" and len(asked) == 6
