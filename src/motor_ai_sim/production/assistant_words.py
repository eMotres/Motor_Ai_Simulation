"""Texts the person says in a language the application does not keep.

The application keeps English, or English and Chinese.  A text in any other language (owner 2026-12-26: names in the application are in English) is
translated before the card is shown, never stored as if it were English; the card then carries what was said and the English text, and the person can
correct it there (the same request once more, with the corrected words).  When the translation cannot be made the card says so and nothing is prepared.

A translation is a paid answer of a language model: one request asks for :data:`MAX_REQUEST` at most and the same words only once, a person outside the staff for
:data:`MAX_DAY` a day (UTC).  Above that the card says what it says when the translator cannot be reached: say it in English or Chinese.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from typing import Any, Optional

from motor_ai_sim.production import models

#: letters of other languages: two Cyrillic, Greek, Hebrew, Arabic or Thai ones in a row (one alone is a symbol: μ, Ω), a Japanese or Korean one, a Latin
#: one with an accent (not Ø, × and ÷ of a drawing).  A Latin text without accents reads as English: its letters do not tell more
_FOREIGN = re.compile(r"[Ͱ-ϿЀ-ԯ֐-ۿ฀-๿]{2}|[ぁ-ゖァ-ヺ가-힣]|(?![×Ø÷ø])[À-ɏ]")
#: what is a name or a title starts with a capital letter, as the page keeps it
_TITLES = ("name", "title")

MAX_REQUEST, MAX_DAY = 40, 200

_SEEN: ContextVar[Optional[dict]] = ContextVar("assistant_words", default=None)


def begin(given: dict) -> None:
    """One request starts; ``given`` is what the card sends back when the person corrects a text."""
    _SEEN.set({"input": given, "texts": [], "asked": 0, "known": {}, "who": ""})


def whose(user: Any) -> None:
    """The person of this request: outside the staff the day is counted too."""
    from motor_ai_sim.development import access
    seen = _SEEN.get()
    if seen is not None and not access.is_staff(user):
        seen["who"] = str((user or {}).get("email") or "")


def on(card: dict) -> dict:
    """The card with the texts that were translated for it."""
    seen = _SEEN.get()
    return {**card, "translated": {k: seen[k] for k in ("input", "texts")}} if seen and seen["texts"] and card.get("kind") in ("fields", "receipt") else card


def foreign(text: Any) -> bool:
    return bool(_FOREIGN.search(str(text or "")))


def _count(key: str, text: str, times: int) -> None:
    """Counts the answers of the translator BEFORE they are asked for."""
    from motor_ai_sim.production.assistant_orders import Refused
    seen = _SEEN.get()
    if seen is None:
        return
    from motor_ai_sim.routes import support
    seen["asked"] += times
    if seen["asked"] > MAX_REQUEST or (seen["who"] and not support.charge_day(seen["who"], "translations", MAX_DAY, times)):
        raise Refused("no_translation", field=key, value=text[:80])


def _english(key: str, text: str) -> str:
    from motor_ai_sim.production import translate as T
    from motor_ai_sim.production.assistant_orders import Refused
    try:
        en = " ".join(T.translate_text(text, "other", "en").split())
    except Exception:                                                 # noqa: BLE001 - the provider's failure; the person reads what to do
        en = ""
    if not en or foreign(en):
        raise Refused("no_translation", field=key, value=text[:80])
    return en[:1].upper() + en[1:] if key in _TITLES else en


def _keep(key: str, said: str, en: str) -> None:
    seen = _SEEN.get()
    if seen is not None and not any(t["key"] == key for t in seen["texts"]):
        seen["texts"].append({"key": key, "said": said, "en": en})


def english(key: str, text: str, fix: bool = True) -> str:
    """The text for a place that keeps ONE text: English and Chinese as said, every other language in English.  ``fix=False``: a word inside a list, which has
    no field of its own on the card."""
    if not foreign(text):
        return text
    known = (_SEEN.get() or {}).get("known", {})
    if text not in known:
        _count(key, text, 1)
        known[text] = _english(key, text)
    en = known[text]
    if fix:
        _keep(key, text, en)
    return en


def both(texts: dict[str, str]) -> dict[str, dict]:
    """The texts in both languages as the page keeps them: what is missing is machine-translated now, so that the person sees it on the card."""
    def one(key: str, text: str) -> tuple[dict, str]:
        if not text:
            return {"en": "", "zh": ""}, ""
        en = _english(key, text) if foreign(text) else ""
        return models.ensure_i18n_translated({"en": en} if en else {"zh" if models._CJK_RE.search(text) else "en": text}), en
    for key, text in texts.items():
        if text:
            _count(key, text, 1 + foreign(text))
    if len(texts) < 2:
        done = [one(k, v) for k, v in texts.items()]
    else:
        with ThreadPoolExecutor(max_workers=len(texts)) as pool:
            done = list(pool.map(one, texts, texts.values()))
    for (key, said), (_pair, en) in zip(texts.items(), done):
        if en:
            _keep(key, said, en)
    return {key: pair for key, (pair, _en) in zip(texts, done)}
