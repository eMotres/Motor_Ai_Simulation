"""The prepared cards of one person: the newest :data:`KEEP_MAX` are kept, those of other people stay.  Generic data."""
from motor_ai_sim.production import assistant_store as S


def card(who, sid="s"):
    return S.new_card(op="part.fill", by=who, sid=sid, body={}, digest="d")


def test_the_oldest_cards_of_a_person_go_first():
    d = {}
    other, first = card("other@example.com"), card("person@example.com", "first")
    S.keep(d, other)
    S.keep(d, first)
    S.mark(d, first["id"], "done", "ord_1")
    made = [card("person@example.com", str(i)) for i in range(S.KEEP_MAX - 1)]
    for c in made:
        S.keep(d, c)
    assert S.find(d, first["id"], "person@example.com")["order_id"] == "ord_1" and len(d["cards"]) == S.KEEP_MAX + 1
    S.keep(d, card("person@example.com", "one more"))
    assert S.find(d, first["id"], "person@example.com") is None and S.find(d, made[0]["id"], "person@example.com") and S.find(d, other["id"], "other@example.com")
    assert len(d["cards"]) == S.KEEP_MAX + 1


def test_a_newer_card_of_the_same_talk_closes_the_older_one():
    d = {}
    a, b = card("person@example.com"), card("person@example.com")
    S.keep(d, a)
    S.keep(d, b)
    assert [c["state"] for c in d["cards"]] == ["replaced", "open"]
