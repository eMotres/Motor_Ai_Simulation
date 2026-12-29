"""The write right of a stored model: one queue per model id, signs of life, a save that cannot be overtaken."""
from __future__ import annotations

import json
import threading

import pytest

from motor_ai_sim.development import cad_write_right as W

A, B, C = "a@example.test", "b@example.test", "c@example.test"


@pytest.fixture
def clock(tmp_path, monkeypatch):
    monkeypatch.setattr(W, "shared_root", lambda: tmp_path)
    t = {"now": 1000.0}
    monkeypatch.setattr(W, "_now", lambda: t["now"])
    t["root"] = tmp_path
    return t


def alive(clock, seconds, *windows):
    """``windows`` keep sending their sign of life for ``seconds``."""
    for _ in range(int(seconds // W.RENEW_S)):
        clock["now"] += W.RENEW_S
        for mid, user, ticket in windows:
            W.renew(mid, user, ticket)


def test_two_models_are_edited_side_by_side(clock):
    assert W.take("motor", A)["state"] == "editing" and W.take("gearbox", B)["state"] == "editing"


def test_one_model_has_one_queue_in_order(clock):
    a, b, c = W.take("m", A), W.take("m", B), W.take("m", C)
    assert [x["state"] for x in (a, b, c)] == ["editing", "waiting", "waiting"] and [b["place"], c["place"]] == [1, 2]
    assert W.status("m") == {"editor": A, "since": 1000.0, "waiting": 2}
    W.release("m", A, a["ticket"])
    assert W.renew("m", C, c["ticket"])["place"] == 1
    assert W.renew("m", B, b["ticket"])["state"] == "editing"


def test_same_account_replacement_keeps_queue_position_and_invalidates_old_ticket(clock):
    old, other = W.take("m", A), W.take("m", B)
    fresh = W.take("m", A)
    assert fresh["state"] == "editing" and fresh["place"] == 0
    assert W.status("m")["waiting"] == 1
    with pytest.raises(W.RightLost, match="Editing went on in another window"):
        W.renew("m", A, old["ticket"])
    with pytest.raises(W.RightLost) as exc:
        with W.writing("m", A, old["ticket"]):
            pass
    assert exc.value.code == "another_window"
    W.release("m", A, old["ticket"])  # stale close is idempotent
    with W.writing("m", A, fresh["ticket"]):
        pass


def test_waiting_same_account_replacement_does_not_jump_other_accounts(clock):
    a, b, c = W.take("m", A), W.take("m", B), W.take("m", C)
    fresh = W.take("m", B)
    assert fresh["state"] == "waiting" and fresh["place"] == 1
    assert W.status("m")["waiting"] == 2
    assert W.renew("m", C, c["ticket"])["place"] == 2
    with pytest.raises(W.RightLost) as lost:
        W.renew("m", B, b["ticket"])
    assert lost.value.code == "another_window"
    W.release("m", A, a["ticket"])
    assert W.renew("m", B, fresh["ticket"])["state"] == "editing"


def test_legacy_duplicate_windows_keep_earliest_place(clock):
    a, b, c = W.take("m", A), W.take("m", B), W.take("m", C)
    path = clock["root"] / "cad_editor/rights/m.json"
    doc = json.loads(path.read_text())
    doc["entries"].insert(2, {**doc["entries"][0], "ticket": W._hash("legacy-second-window")})
    path.write_text(json.dumps(doc))
    fresh = W.take("m", A)
    assert fresh["place"] == 0 and W.status("m")["waiting"] == 2
    assert W.renew("m", B, b["ticket"])["place"] == 1
    assert W.renew("m", C, c["ticket"])["place"] == 2
    for old in (a["ticket"], "legacy-second-window"):
        with pytest.raises(W.RightLost) as lost:
            W.renew("m", A, old)
        assert lost.value.code == "another_window"


def test_concurrent_same_account_takes_leave_one_live_claim(clock):
    got = []
    threads = [threading.Thread(target=lambda: got.append(W.take("m", A))) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(got) == 8 and W.status("m")["waiting"] == 0
    valid = []
    for claim in got:
        try:
            assert W.renew("m", A, claim["ticket"])["state"] == "editing"
            valid.append(claim)
        except W.RightLost as exc:
            assert exc.code == "another_window"
    assert len(valid) == 1


def test_a_broken_connection_frees_the_right_and_the_old_window_stays_refused(clock):
    a, b = W.take("m", A), W.take("m", B)
    alive(clock, W.LIVE_S + W.RENEW_S, ("m", B, b["ticket"]))
    assert W.renew("m", B, b["ticket"])["state"] == "editing" and W.status("m")["editor"] == B
    for call in (lambda: W.renew("m", A, a["ticket"]), lambda: W.writing("m", A, a["ticket"]).__enter__()):
        with pytest.raises(W.RightLost):
            call()


def test_an_expired_ticket_is_refused_also_when_nobody_waits(clock):
    a = W.take("m", A)
    clock["now"] += W.LIVE_S + 1
    assert W.status("m")["editor"] is None
    with pytest.raises(W.RightLost):
        with W.writing("m", A, a["ticket"]):
            raise AssertionError("written")
    assert W.take("m", A)["state"] == "editing"


def test_an_idle_editor_gives_way_only_to_somebody_who_waits(clock):
    a = W.take("m", A)
    alive(clock, 2 * W.IDLE_S, ("m", A, a["ticket"]))
    assert W.status("m")["editor"] == A
    W.renew("m", A, a["ticket"], changed=True)
    b = W.take("m", B)
    alive(clock, W.IDLE_S - 2 * W.RENEW_S, ("m", A, a["ticket"]), ("m", B, b["ticket"]))
    assert W.status("m")["editor"] == A
    clock["now"] += 3 * W.RENEW_S
    assert W.renew("m", B, b["ticket"])["state"] == "editing"
    alive(clock, W.IDLE_S - 2 * W.RENEW_S, ("m", B, b["ticket"]))                   # the time in the queue does not count as idle
    assert W.status("m")["editor"] == B


def test_a_save_frees_the_right_and_a_failed_one_keeps_it(clock):
    a, b = W.take("m", A), W.take("m", B)
    with pytest.raises(OSError):
        with W.writing("m", A, a["ticket"]):
            raise OSError("disk full")
    assert W.status("m")["editor"] == A
    with pytest.raises(W.RightLost):
        with W.writing("m", B, b["ticket"]):
            raise AssertionError("written from the queue")
    with W.writing("m", A, a["ticket"]):
        pass
    assert W.status("m") == {"editor": B, "since": 1000.0, "waiting": 0}


def test_without_a_ticket_a_save_passes_only_while_nobody_edits(clock):
    with W.writing("m", C, None):
        pass
    a = W.take("m", A)
    with pytest.raises(W.RightLost, match="is editing"):
        with W.writing("m", C, None):
            raise AssertionError("written")
    W.release("m", A, a["ticket"])
    with W.writing("m", C, None):
        pass


def test_a_ticket_counts_for_its_account_and_its_model_only_and_is_not_stored(clock):
    a = W.take("m", A)
    for mid, user in (("m", B), ("other", A)):
        with pytest.raises(W.RightLost):
            W.renew(mid, user, a["ticket"])
    W.release("m", B, a["ticket"])
    assert W.status("m")["editor"] == A
    assert a["ticket"] not in (clock["root"] / "cad_editor/rights/m.json").read_text()
    assert "ticket" not in json.dumps(W.status("m"))


def test_many_at_once_get_one_right(clock):
    got = []
    threads = [threading.Thread(target=lambda i=i: got.append(W.take("m", "p%d@example.test" % i)["state"])) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(got) == ["editing"] + ["waiting"] * 11


def test_nobody_moves_in_while_a_version_is_written(clock):
    a, seen, done = W.take("m", A), [], threading.Event()

    def other():
        seen.append(W.take("m", B)["state"])
        done.set()

    with W.writing("m", A, a["ticket"]):
        t = threading.Thread(target=other)
        t.start()
        assert not done.wait(0.3)
    t.join()
    assert seen == ["editing"]


def test_automatic_turn_refuses_every_live_claim_and_releases_after_failure(clock):
    holder = W.take("m", A)
    W.take("m", B)
    with pytest.raises(W.RightLost, match="active write right"):
        with W.automatic("m", C):
            raise AssertionError("must not write")
    W.release("m", A, holder["ticket"])
    assert W.status("m")["editor"] == B
    with pytest.raises(W.RightLost, match="active write right"):
        with W.automatic("m", C):
            raise AssertionError("must not bypass waiter")
    # A separate empty model verifies the finally clause on failed storage.
    with pytest.raises(OSError):
        with W.automatic("empty", C):
            assert W.status("empty")["editor"] == C
            raise OSError("storage failed")
    assert W.status("empty")["editor"] is None


def test_automatic_turn_serializes_competing_claims(clock):
    entered, leave, finished = threading.Event(), threading.Event(), threading.Event()
    seen, errors = [], []

    def claim():
        try:
            with W.automatic("m", A):
                entered.set()
                assert leave.wait(2)
        except BaseException as exc:
            errors.append(exc)

    def waiter():
        try:
            seen.append(W.take("m", B)["state"])
            finished.set()
        except BaseException as exc:
            errors.append(exc)

    first = threading.Thread(target=claim)
    first.start()
    assert entered.wait(2)
    second = threading.Thread(target=waiter)
    second.start()
    assert not finished.wait(0.1)
    leave.set()
    first.join(2)
    second.join(2)
    assert not first.is_alive() and not second.is_alive() and not errors and seen == ["editing"]


def test_limits_and_names(clock):
    for i in range(W.MAX_ENTRIES):
        W.take("m", "person%d@example.test" % i)
    with pytest.raises(W.RightLost):
        W.take("m", "extra@example.test")
    assert W.take("m", "person0@example.test")["state"] == "editing"
    for bad in ("", "../x", "a/b", ".hidden"):
        with pytest.raises(ValueError):
            W.take(bad, A)
