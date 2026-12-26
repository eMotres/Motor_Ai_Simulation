"""A model or the translator answers in seconds.  While it does the server goes on answering everybody else: it is asked in a thread, and never while a file of the
production is locked.  Generic fixtures; the translator and the model are functions here."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import time
from types import SimpleNamespace as NS

import httpx
import pytest

from motor_ai_sim.development import spec_assistant as A
from motor_ai_sim.production import store, translate as T
from motor_ai_sim.routes import support
from tests.test_assistant_projects import projects  # noqa: F401
from tests.test_assistant_spec import spec  # noqa: F401
from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_order import URL, env  # noqa: F401

EN = {"en": "ordinary words", "zh": "", "src_lang": "en"}


def in_the_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


@pytest.fixture()
def asked(monkeypatch):
    """What the translator was asked, and where: ``[(text, in the loop, the production's files were free)]``."""
    out = []

    def translate(text, src, tgt, http_post=None):
        other, free = ThreadPoolExecutor(3), True
        jobs = [other.submit(store.mutate_file, DIE, CONFIG, name, lambda d: None) for name in ("threads.json", "parts.json", "proposals.json")]
        try:
            for job in jobs:
                job.result(timeout=3)
        except TimeoutError:                                          # locked by who asks the translator
            free = False
        other.shutdown(wait=False)
        out.append((text, in_the_loop(), free))
        return "译文" if tgt == "zh" else "in English"
    monkeypatch.setattr(T, "translate_text", translate)
    return out


def write(env, method, path, body, who="engineer"):  # noqa: F811
    r = env["client"].request(method, URL + path, headers=env[who], json=body)
    assert r.status_code == 200, (path, r.text)
    return r.json()


def test_every_translated_text_of_a_production(env, asked):  # noqa: F811
    tid = write(env, "POST", "/threads", {"part_id": "pt_shaft"}, "oem_nda")["id"]
    said = write(env, "POST", f"/threads/{tid}/messages", {"text": EN, "src_lang": "en"}, "oem_nda")["messages"][-1]
    assert said["text"]["zh"] == "译文" and said["text"]["status"]["zh"] == "machine"
    proposal = write(env, "POST", "/proposals", {"part_id": "pt_shaft", "text": EN}, "oem_nda")
    assert write(env, "POST", f"/proposals/{proposal['id']}/accept", {"note": EN})["decision_note"]["zh"] == "译文"
    assert write(env, "POST", f"/proposals/{proposal['id']}/reject", {})["decision_note"] is None
    part = write(env, "POST", "/parts", {"name": {"en": "Washer"}, "description": EN, "material": "钢"})
    assert part["description"]["zh"] == "译文" and part["material_i18n"] == {"zh": "钢", "en": "in English"}
    write(env, "PATCH", "/parts/" + part["id"], {"description": EN, "material_i18n": {"en": "steel", "zh": ""}, "spec": "磨"})
    kept = next(p for p in store.load_file(DIE, CONFIG, "parts.json")["parts"] if p["id"] == part["id"])
    assert (kept["material"], kept["material_i18n"]["en"], kept["spec"], kept["spec_i18n"]["en"], kept["description"]["zh"]) == ("译文", "steel", "磨", "in English", "译文")
    write(env, "PUT", "/process", {"sections": [{"title": EN, "body": EN}]})
    assert store.load_file(DIE, CONFIG, "process.json")["sections"][0]["body"]["zh"] == "译文"
    write(env, "POST", "/revisions/preview", {"summary": EN, "changes": [EN]})
    assert len(asked) >= 12 and [a for a in asked if a[1] or not a[2]] == []


def test_a_translation_asked_for_again(env, asked, monkeypatch):  # noqa: F811
    tid = write(env, "POST", "/threads", {"part_id": "pt_shaft"}, "oem_nda")["id"]
    ref = lambda m: {"entity": "thread", "entity_id": tid, "message_id": m["id"], "field": "text"}     # noqa: E731
    kept = lambda m: next(x for t in store.load_file(DIE, CONFIG, "threads.json")["threads"] for x in t["messages"] if x["id"] == m["id"])["text"]      # noqa: E731
    works = T.translate_text

    def fails(*_a, **_k):
        raise T.TranslateError("not reachable")
    monkeypatch.setattr(T, "translate_text", fails)
    said = write(env, "POST", f"/threads/{tid}/messages", {"text": EN, "src_lang": "en"}, "oem_nda")["messages"][-1]
    write(env, "POST", "/translate/retry", ref(said), "oem_nda")
    assert kept(said)["status"]["zh"] == "pending" and not kept(said)["zh"]
    monkeypatch.setattr(T, "translate_text", works)
    write(env, "POST", "/translate/retry", ref(said), "oem_nda")
    assert kept(said)["status"]["zh"] == "machine" and kept(said)["zh"] == "译文" and asked == [("ordinary words", False, True)]
    for wrong, code in (({**ref(said), "message_id": "msg_none"}, 404), ({**ref(said), "field": "id"}, 400), ({**ref(said), "entity": "none"}, 400)):
        assert env["client"].post(URL + "/translate/retry", headers=env["engineer"], json=wrong).status_code == code
    write(env, "POST", "/translate/confirm", {**ref(said), "lang": "zh"}, "oem_nda")
    assert kept(said)["status"]["zh"] == "confirmed"


def test_the_answers_are_waited_for_apart_from_the_other_requests(env, monkeypatch):  # noqa: F811
    """Fifty answers of the assistant at once, each after a second: an ordinary request is served meanwhile."""
    monkeypatch.setattr(support, "chat", lambda *_a, **_k: time.sleep(1) or {"reply": "An answer."})

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env["client"].app), base_url="http://testserver") as client:
            slow = [asyncio.create_task(client.post("/api/support/chat", json={"messages": [{"role": "user", "content": "hello"}]})) for _ in range(50)]
            await asyncio.sleep(0.2)
            began = time.monotonic()
            assert (await client.get("/api/version")).status_code == 200
            took = time.monotonic() - began
            assert {(r.status_code, r.json()["reply"]) for r in await asyncio.gather(*slow)} == {(200, "An answer.")}
            return took
    assert asyncio.run(main()) < 0.7


def test_the_specification_assistant(spec, monkeypatch):  # noqa: F811
    where = []

    def create(**_kw):
        where.append(in_the_loop())
        return NS(content=[NS(type="text", text="An answer.")], stop_reason="end_turn", usage=NS(input_tokens=1, output_tokens=1))
    monkeypatch.setattr(support, "_effective", lambda: {"provider": "anthropic", "anthropic": {"key": "k", "model": "claude-haiku-5-5"}, "gemini": {"key": "", "model": ""}})
    monkeypatch.setattr(support, "_anthropic_client", lambda key: NS(messages=NS(create=create)))
    A.reset_limits()
    r = spec["client"].post("/api/projects/alpha/spec/assistant", headers=spec["customer_eng"], json={"messages": [{"role": "user", "content": "hello"}], "lang": "en"})
    assert r.status_code == 200 and r.json()["reply"] == "An answer." and where == [False]
    kept = spec["client"].get("/api/projects/alpha/spec/assistant/history", headers=spec["customer_eng"]).json()["messages"]
    assert [m["role"] for m in kept] == ["user", "assistant"]
