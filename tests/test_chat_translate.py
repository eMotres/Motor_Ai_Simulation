"""One message of the chat in another language: what goes to the model, what is checked in its answer, and that nothing of a text stays."""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import chat_calls as CC, chat_translate as T
from motor_ai_sim.routes import chat_integration as CI

KEY = "k" * 40
PATH = "/api/integrations/chat/translate"
RU = "Момент 1,5 Н·м при 12 000 об/мин, согласен"
EN = "Torque is 1.5 N·m at 12,000 rpm, agreed"


class Model:
    """Answers one after the other and remembers what it was asked."""

    def __init__(self, *answers, stop="end_turn"):
        self.answers, self.stop, self.asked = list(answers), stop, []

    def __call__(self, body):
        self.asked.append(body)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": a}], "stop_reason": self.stop,
                "usage": {"input_tokens": 1000, "output_tokens": 100}}


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", KEY)
    for k in ("CHAT_TRANSLATE_MODEL", "CHAT_TRANSLATE_SECOND_MODEL"):
        monkeypatch.delenv(k, raising=False)
    CC.reset_seen()
    app = FastAPI()
    app.include_router(CI.router)
    yield TestClient(app)
    CC.reset_seen()


def call(web, *, key=KEY, **d):
    raw, ts = json.dumps({"n": secrets.token_urlsafe(18), **d}).encode(), str(int(time.time()))
    return web.post(PATH, content=raw, headers={CC.H_TS: ts, CC.H_SIG: CC.signature(key, "POST", PATH, ts, hashlib.sha256(raw).hexdigest())})


def test_a_message_is_translated_and_its_price_told(web, monkeypatch, caplog):
    m = Model(EN)
    monkeypatch.setattr(T, "_post", m)
    with caplog.at_level(logging.INFO):
        r = call(web, text=RU, to="en", about="Какой момент?", names=["Vadim", "Opus blue"])
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.json() == {"text": EN, "numbers": True, "model": "claude-haiku-5-5", "usd": 0.00015}
    asked = m.asked[0]
    assert asked["model"] == "claude-haiku-5-5" and "thinking" not in asked and "write it in English" in asked["system"]
    assert "Vadim, Opus blue" in asked["system"] and "зубцовый момент" in asked["system"]
    said = asked["messages"][0]["content"]
    assert RU in said and "Какой момент?" in said and said.endswith("Write the message in English.")
    assert not any(x in caplog.text for x in (RU, EN, "Какой", "Vadim"))


def test_another_language_or_other_digits_go_to_the_second_model(monkeypatch):
    m = Model(RU, EN)                                       # left as it was
    d = T.translate(RU, "en", post=m)
    assert (d["text"], d["numbers"], d["model"]) == (EN, True, "claude-sonnet-5-5") and [a["model"] for a in m.asked] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert d["usd"] == pytest.approx(0.00015 + 0.003)       # both are counted
    assert T.translate(RU, "en", post=Model(EN.replace("1.5", "15.5"), EN))["numbers"] is True
    d = T.translate(RU, "en", post=Model(EN.replace("1.5", "2.5"), EN.replace("1.5", "3.5")))
    assert d["numbers"] is False and "3.5" in d["text"]     # shown with its mark
    half = "Torque is 1.5 N·m. При 12 000 об/мин согласен"
    assert T.translate(RU, "en", post=Model(half, EN))["text"] == EN
    # The second one fails: the first is taken when it is in the language at all.
    assert T.translate(RU, "en", post=Model("Torque is 1.5 N·m", OSError()))["numbers"] is False
    with pytest.raises(T.Failed):
        T.translate(RU, "en", post=Model(RU + ".", RU + "!"))
    # Names and part numbers alone stay as they are.
    assert T.translate("NU 209 ECP", "ru", post=Model("NU 209 ECP", "NU 209 ECP"))["text"] == "NU 209 ECP"


@pytest.mark.parametrize("text,lang", [
    ("Привет", "ru"), ("Hello", "en"), ("同意", "zh"), ("12,5 + 3", ""), ("👍", ""), ("", ""),
    ("По NU 209 ECP: ход 1,2 мм, см. [SKF](https://www.skf.com/uk/products/rolling-bearings) и gears.csv", "ru"),
    ("同意 Astra 和 Opus 的意见：Yanmar 4JH110, 54 kW", "zh"), ("Agreed, Вадим", "en"), ("@Fusion astra 6.3h, поправь", "ru")])
def test_the_language_is_read_from_the_letters(text, lang):
    assert T.language(text) == lang


@pytest.mark.parametrize("unit", [".", "a.", "h", "`", "`a`b.", "https:/", "电机的气隙是"])
def test_a_message_without_spaces_is_read_as_fast_as_any_other(unit):
    text = (unit * T.TEXT_MAX)[:T.TEXT_MAX]
    began = time.process_time()
    T.language(text), T.left_over(text, "en")
    assert time.process_time() - began < 0.2


def test_links_code_and_file_names_do_not_count():
    assert T._AS_IT_IS.sub("", "см. [SKF](https://www.skf.com/uk) и `code here`, drawing_v2.step, @Vadim #7") == "см.  и , ,  "


def test_digits_count_alike_in_every_way_of_writing():
    assert T.digits("1,5 мм, 12 000, 25.12.2026") == T.digits("12,000 and 1.5 mm on 2026-12-25") != T.digits("1,5 мм")


@pytest.mark.parametrize("a,b", [
    ("The shaft goes out on 28 December", "转轴将于12月28日发出"), ("The shaft goes out on 28 December", "Вал уходит 28 декабря"),
    ("Срок до 28.05, момент 1,05 Н·м", "截止日期为5月28日，转矩1.05 N·m"), ("Срок 05.01.2026", "January 5, 2026"), ("2026-05-28", "2026年5月28日"),
    ("в декабре и в мае", "12月和5月"), ("in October", "十月"), ("in December", "十二月"), ("Jan 12, 2027", "2027年1月12日"), ("28.05 и 30.05", "5月28日和5月30日"),
    ("В марте 40 штук", "40 pieces in March"), ("May I send 3 of them?", "Можно отправить 3?"), ("сталь мартенситная 1.4542", "martensitic steel 1.4542")])
def test_a_month_may_be_named_or_a_number(a, b):
    assert T.same_numbers(a, b) and T.same_numbers(b, a)


@pytest.mark.parametrize("a,b", [
    ("on 28 December", "12月27日"), ("on 28 December", "11月28日"), ("28 декабря 12 штук", "12月28日"), ("зазор 1,05 мм", "间隙1.5 mm"), ("28.05 mm", "28.5 mm"),
    ("в мае 1,05 мм", "5月，1.5 mm"), ("срок 28.05", "6月28日"), ("20 instead of 4", "4 instead of 2"),
    ("goes out on 28 December, 12 pieces", "28号发货，共12件"), ("12 magnets", "12月")])
def test_another_number_is_seen_beside_a_date(a, b):
    assert not T.same_numbers(a, b) and not T.same_numbers(b, a)


def test_a_date_in_chinese_needs_no_second_model():
    zh = "转轴将于12月28日发出"
    d = T.translate("The shaft goes out on 28 December", "zh", post=Model(zh))
    assert d == {"text": zh, "numbers": True, "model": "claude-haiku-5-5", "usd": 0.00015}


def test_what_goes_wrong_is_a_code_without_a_word_of_the_text(web, monkeypatch, caplog):
    monkeypatch.setattr(T, "_post", Model(OSError("net " + RU)))
    r = call(web, text=RU, to="en")
    assert (r.status_code, r.json()["error"]) == (503, "unavailable") and RU not in caplog.text
    monkeypatch.setattr(T, "_post", Model(EN, stop="max_tokens"))
    r = call(web, text=RU, to="en")
    assert (r.status_code, r.json()) == (422, {"error": "too_long", "usd": 0.00015})
    monkeypatch.setattr(T, "_post", Model(EN, stop="refusal"))
    assert call(web, text=RU, to="en").json()["error"] == "unavailable"
    monkeypatch.undo()
    monkeypatch.setenv("MOTRES_CHAT_CALLS_SECRET", KEY)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert call(web, text=RU, to="en").json()["error"] == "unavailable"  # no key: nothing is asked


def test_only_the_chat_and_only_in_the_agreed_form(web, monkeypatch):
    monkeypatch.setattr(T, "_post", Model())                # nobody asks it
    good = {"text": RU, "to": "en"}
    assert call(web, key="x" * 40, **good).status_code == 401
    for bad in ({"to": "en"}, {"text": " ", "to": "en"}, {"text": RU, "to": "de"}, {"text": RU, "to": ["en"]}, good | {"about": 1}, good | {"about": "x" * 1001},
                good | {"names": "Vadim"}, good | {"names": ["a\nb"]}, good | {"names": ["x"] * 61}, good | {"model": "x"}):
        assert (call(web, **bad).status_code, call(web, **bad).json()) == (422, {"error": "bad_request"}), bad
    assert call(web, text="я" * 16001, to="en").json() == {"error": "too_long"}
    assert call(web, text="я" * 30000, to="en").status_code == 413
    monkeypatch.delenv("MOTRES_CHAT_CALLS_SECRET")
    assert call(web, **good).status_code == 404


def test_not_more_than_some_at_one_time(web, monkeypatch):
    monkeypatch.setattr(T, "_post", Model(EN, EN))
    taken = [T._PLACES.acquire(blocking=False) for _ in range(T.AT_ONCE)]
    try:
        r = call(web, text=RU, to="en")
        assert all(taken) and r.status_code == 429 and r.headers["retry-after"] == "2"
    finally:
        for _ in taken:
            T._PLACES.release()
    assert call(web, text=RU, to="en").status_code == 200 and call(web, text=RU, to="en").status_code == 200  # places come back


def test_a_model_without_a_known_price_is_not_used(monkeypatch):
    monkeypatch.setenv("CHAT_TRANSLATE_MODEL", "claude-unknown")
    assert T.model() == "claude-haiku-5-5"
    monkeypatch.setenv("CHAT_TRANSLATE_MODEL", "claude-sonnet-5-5")
    assert T.model() == "claude-sonnet-5-5" and T.payload(T.model(), RU, "zh")["output_config"] == {"effort": "low"}
