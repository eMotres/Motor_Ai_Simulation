"""A text in another language than the application keeps (owner 2026-12-26): it is translated before the card is shown, the person corrects it on the card, and it is never
stored as if it were English.  Generic fixtures; the translator is a table here."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import assistant_words as W, translate as T
from tests.test_assistant_fields import fill, part_of, saved, shown
from tests.test_assistant_orders import chat, prepare  # noqa: F401
from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_order import URL, env, order  # noqa: F401

EN = {"шайба M3": "washer M3", "нержавейка A2": "stainless steel A2", "вторая шайба": "second washer", "вал ротора": "rotor shaft", "без подшипников": "without bearings",
      "Unterlegscheibe für M3": "washer for M3", "длина": "length"}


@pytest.fixture()
def words(monkeypatch):
    """The translator: what it was asked, and what it knows."""
    asked = []

    def translate(text, src, tgt, http_post=None):
        asked.append((text, src, tgt))
        if tgt == "zh":
            return "译：" + "".join(ch for ch in text if ch.isdigit())
        if text not in EN:
            raise T.TranslateError("not reachable")
        return EN[text]
    monkeypatch.setattr(T, "translate_text", translate)
    return asked


@pytest.mark.parametrize("text, yes", [
    ("шайба M3", True), ("Unterlegscheibe für M3", True), ("ワッシャー", True), ("와셔", True), ("ροδέλα", True), ("Washer M3", False), ("垫圈 M3", False), ("Ø20 × 3, 5 µm", False), ("μ 0.1", False),
    ("10 Ω", False), ("", False), (None, False)])
def test_what_is_another_language(text, yes):
    assert W.foreign(text) is yes


def test_a_new_part_named_in_russian(env, words):  # noqa: F811
    given = {"name": "шайба M3", "material": "нержавейка A2", "qty": "6"}
    card = fill(env, "part.add", **given)
    assert card["translated"] == {"input": given, "texts": [{"key": "name", "said": "шайба M3", "en": "Washer M3"}, {"key": "material", "said": "нержавейка A2", "en": "stainless steel A2"}]}
    assert shown(card)[("Washer M3", "Kind")] == ("", "Purchased") and {r["of"]["zh"] for r in card["rows"]} == {"译：3"}
    corrected = fill(env, "part.add", **{**given, "name": "Flat washer M3"})
    assert [t["key"] for t in corrected["translated"]["texts"]] == ["material"]
    kept = part_of(saved(env, corrected)["item"])
    assert kept["name"]["en"] == "Flat washer M3" and "stainless steel A2" in str(kept) and not W.foreign(str(kept))


def test_another_language_with_latin_letters(env, words):  # noqa: F811
    assert shown(fill(env, "part.add", name="Unterlegscheibe für M3"))[("Washer for M3", "Kind")] == ("", "Purchased")


def test_english_and_chinese_stay_as_said(env, words):  # noqa: F811
    assert "translated" not in fill(env, "part.add", name="Washer M4") and "translated" not in fill(env, "part.add", name="垫圈")
    assert not [a for a in words if a[1] == "other"]


def test_the_part_is_there_already_under_its_english_name(env, words):  # noqa: F811
    card = fill(env, "part.add", name="вал ротора")
    assert card["kind"] == "refused" and card["reason"] == "part_exists" and card["names"][0]["en"] == "Rotor shaft"


def test_nothing_is_stored_as_english_without_a_translation(env, words):  # noqa: F811
    for op, given, key in (("part.add", {"name": "гайка"}, "name"), ("part.fill", {"part": "shaft", "coating": "воронение"}, "coating"), ("schedule.fill", {"phase": "assembly", "status": "blocked", "note": "ждём"}, "note")):
        card = fill(env, op, **given)
        assert (card["kind"], card["reason"], card["field"]) == ("refused", "no_translation", key), card


def test_the_material_and_a_note_of_the_other_operations(env, words):  # noqa: F811
    card = fill(env, "part.fill", part="shaft", material="нержавейка A2")
    assert card["translated"]["texts"][0]["en"] == "stainless steel A2"
    saved(env, card)
    assert not W.foreign(str(part_of("pt_shaft"))) and "stainless steel A2" in str(part_of("pt_shaft"))
    card = fill(env, "schedule.fill", phase="assembly", status="blocked", note="без подшипников")
    assert card["translated"]["texts"] == [{"key": "note", "said": "без подшипников", "en": "without bearings"}]
    assert "without bearings" in [now for _was, now in shown(card).values()]


def test_a_word_inside_a_list_has_no_field_of_its_own(env, words):  # noqa: F811
    card = fill(env, "test.add", dimensions="длина = 20 mm")
    assert shown(card)[("length", "Dimension")] == ("", "20 mm") and "translated" not in card


def test_the_translator_reads_the_language_itself(monkeypatch):
    sent = []

    def post(payload, timeout):
        sent.append(payload)
        return {"content": [{"type": "text", "text": "washer"}], "stop_reason": "end_turn"}
    assert T.translate_text("шайба", "other", "en", http_post=post) == "washer"
    assert "the language it is written in" in str(sent[0]) and "English" in str(sent[0])
    for pair in (("en", "other"), ("ru", "en")):
        with pytest.raises(T.TranslateError):
            T.translate_text("шайба", *pair, http_post=post)
