"""The assistant submits a specification only on the word of the person: a marker in the model's answer alone freezes no version and sends no letter.  Generic data; the model
is a list of answers here."""
from __future__ import annotations

import pytest

from motor_ai_sim.development import models, spec_assistant as A, store as PS
from motor_ai_sim.routes import support
from tests.test_assistant_one import FakeClient
from tests.test_assistant_projects import projects  # noqa: F401
from tests.test_assistant_spec import spec  # noqa: F401
from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import env  # noqa: F401

ASKS = "It can be submitted now. Submit it now?"


def said(text, before=ASKS):
    return [{"role": "user", "content": "The torque is 5 N·m"}, {"role": "assistant", "content": before}, {"role": "user", "content": text}]


@pytest.mark.parametrize("text", ["yes, submit", "Submit it please", "yes", "OK, go ahead", "send it", "да", "да, отправляй", "подавай", "是的，提交", "好的", "确认提交"])
def test_the_word(text):
    assert A.asked_to_submit(said(text))


@pytest.mark.parametrize("text", ["Thank you, that is all for today.", "Please do not submit anything yet.", "can I submit it?", "submit it later", "send me the list of what is missing",
                                  "не отправляй", "отправь мне список", "нет", "先别提交", "可以提交吗", "", "yes " * 100])
def test_no_word(text):
    assert not A.asked_to_submit(said(text))


def test_a_plain_yes_answers_the_question_that_was_asked():
    assert not A.asked_to_submit(said("yes", "Is the continuous torque 5 N·m?")) and A.asked_to_submit(said("submit", "Is the continuous torque 5 N·m?"))
    assert not A.asked_to_submit([]) and not A.asked_to_submit([{"role": "user", "content": A.KICKOFF}])


@pytest.mark.parametrize("path", ["/api/support/chat", "/api/projects/alpha/spec/assistant"])
def test_the_marker_alone_submits_nothing(spec, monkeypatch, path):  # noqa: F811
    monkeypatch.setattr(models, "validation_errors", lambda draft: [])                     # complete: what is asked here is who said it
    monkeypatch.setattr(support, "_effective", lambda: {"provider": "anthropic", "anthropic": {"key": "k", "model": "claude-haiku-5-5"}, "gemini": {"key": "", "model": ""}})
    client = FakeClient(*[["Fine.\n[[SUBMIT_SPEC]]"]] * 2)
    monkeypatch.setattr(support, "_anthropic_client", lambda key: client)
    A.reset_limits()
    support.reset_limits()

    def turn(text):
        body = {"messages": said(text), "lang": "en", "place": {"project_id": "alpha"}}
        r = spec["client"].post(path, headers=spec["customer_eng"], json=body)
        assert r.status_code == 200, r.text
        return r.json(), PS.load_json("alpha", "spec/index.json", {"versions": []})["versions"]
    out, versions = turn("Thank you, that is all for today.")
    assert versions == [] and "submitted" not in out and "SUBMIT_SPEC" not in out["reply"] and "yes, submit" in out["reply"]
    out, versions = turn("yes, submit")
    assert len(versions) == 1 and out["submitted"]["version"] == 1
