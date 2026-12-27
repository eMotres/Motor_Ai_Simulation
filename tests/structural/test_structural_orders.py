"""Engine orders and blocked speeds: the pure part (no FEM, no numpy).  The reference cases are called engine A and engine B."""
import json
import random

import pytest

from motor_ai_sim.structural import orders, setup

STEEL = {"name": "Steel", "E": 210000.0, "nu": 0.3, "rho": 7850.0, "yield_mpa": 355.0, "alpha": 12e-6}
BOX = {"bodies": [{"name": "A"}], "diagonal": 20.0, "size": 2.0, "faces": [{"type": "plane"}, {"type": "cylinder", "radius": 3.0, "ends": []}]}
ORDERS = [2, 4, 6, 8]


def exc(**kw):
    return orders.clean({"orders": ORDERS, "rpm_min": 800, "rpm_max": 3683, "working": [3683], "margin_pct": 0, **kw})


# ── the reference cases ────────────────────────────────────────────────────────────────────────────────────────────

def pair(t, mode, order):
    return next(p for p in t["pairs"] if p["mode"] == mode and p["order"] == order)


def ranges(t, state):
    return [(r["from"], r["to"]) for r in t["bands"] if r["state"] == state]


def order_row(t, n):
    return next(r for r in t["by_order"] if r["order"] == n)


HIGH = 1e5                                                     # a far mode, so that everything below it is known


def full(stiff, soft=None, change=0.0, high=True):
    """Complete evidence: both supports, both meshes (the coarse one ``change`` of the fine value higher) and modes far above the orders."""
    stiff, soft = list(stiff), list(stiff if soft is None else soft)
    if high:
        stiff, soft = stiff + [HIGH], soft + [HIGH]
    up = lambda v: [f if f == HIGH else f * (1 + change) for f in v]
    return {"stiff": stiff, "soft": soft, "stiff_coarse": up(stiff), "soft_coarse": up(soft)}


A = full([317.0], [199.0])
B = full([382.0], [329.0])


def test_engine_a_depends_on_the_support_at_the_working_speed():
    t = orders.table(A, exc())
    assert pair(t, 1, 6)["soft_rpm"] == pytest.approx(1990.0) and pair(t, 1, 6)["stiff_rpm"] == pytest.approx(3170.0)
    assert pair(t, 1, 4)["soft_rpm"] == pytest.approx(2985.0) and pair(t, 1, 4)["stiff_rpm"] == pytest.approx(4755.0)
    # margin 0: nothing is blocked as a range, the whole span 1492.5 ... end depends on the support (orders 8, 6, 4 overlap)
    assert ranges(t, "blocked") == []
    assert len(ranges(t, "support")) == 1 and ranges(t, "support")[0] == pytest.approx((1492.5, 3683.0))
    assert t["clear"] == [{"from": 800.0, "to": pytest.approx(1343.25), "rpm": [800, 1343]}]                 # 1492.5 x 0.9: below that it is "close"
    assert ranges(t, "close")[0] == pytest.approx((1343.25, 1492.5))
    w = t["working"][0]
    assert w["state"] == "support" and w["made_by"] == [{"mode": 1, "order": 4}]
    n = w["nearest"]
    assert (n["mode"], n["order"], n["between"], n["distance_pct"]) == (1, 4, True, 0.0)
    # per order: order 6 from 1990 to 3170, order 4 from 2985 to the end of the range
    r6, r4 = order_row(t, 6)["support"][0], order_row(t, 4)["support"][0]
    assert (r6["from"], r6["to"]) == pytest.approx((1990.0, 3170.0)) and (r4["from"], r4["to"]) == pytest.approx((2985.0, 3683.0))
    assert order_row(t, 4)["blocked"] == [] and [r["order"] for r in t["by_order"]] == [2.0, 4.0, 6.0, 8.0]
    assert order_row(t, 2)["support"] == []                                  # order 2 lies far above the range


def test_engine_a_with_a_margin_of_ten_percent_worked_out_by_hand():
    t = orders.table(A, exc(margin_pct=10))
    # blocked: order 8 soft 1492.5 -> 1343.25-1641.75; order 6 soft 1990 -> 1791-2189 and stiff 2377.5 (order 8) -> 2139.75-2615.25;
    # order 4 soft 2985 -> 2686.5-3283.5 and order 6 stiff 3170 -> 2853-3487.  Joined: three ranges.
    b = ranges(t, "blocked")
    assert [tuple(round(x, 2) for x in r) for r in b] == [(1343.25, 1641.75), (1791.0, 2615.25), (2686.5, 3487.0)]
    assert [tuple(round(x, 2) for x in r) for r in ranges(t, "support")] == [(1641.75, 1791.0), (2615.25, 2686.5), (3487.0, 3683.0)]
    assert t["clear"] == [{"from": 800.0, "to": 1343.25, "rpm": [800, 1343]}] and ranges(t, "close") == []      # the margin is 10: no "close" state
    w = t["working"][0]
    assert w["state"] == "support" and {"mode": 1, "order": 4} in w["made_by"]                  # 3683 lies above 3283.5 and above 3487


def test_engine_b_is_close_at_margin_zero_blocked_with_a_mesh_change_and_at_ten_percent():
    e = dict(rpm_max=3200, working=[3060])
    t = orders.table(B, exc(**e))
    assert (pair(t, 1, 8)["soft_rpm"], pair(t, 1, 8)["stiff_rpm"]) == pytest.approx((2467.5, 2865.0))
    assert not any(p["order"] == 6 and p["soft_rpm"] < 3200 for p in t["pairs"])               # order 6 crosses at 3290 and 3820: above the range
    assert len(ranges(t, "support")) == 1 and ranges(t, "support")[0] == pytest.approx((2467.5, 2865.0))
    w = t["working"][0]
    assert w["state"] == "close" and {"mode": 1, "order": 8} in w["made_by"]
    assert t["clear"] == [{"from": 800.0, "to": pytest.approx(2220.75), "rpm": [800, 2220]}]                       # nothing above: order 6 crosses at 3290 (soft), above the range, and counts
    assert t["close_pct"] == 10.0 and all(m["margin_pct"] == m["mesh_pct"] == 0.0 for m in t["margins"])
    n = w["nearest"]
    assert (n["mode"], n["order"], n["support"], n["between"]) == (1, 8, "stiff", False)
    assert n["rpm"] == pytest.approx(2865.0) and n["distance_pct"] == pytest.approx(6.806, abs=0.001)      # of the crossing, as the margin

    # a mesh change of 8 % is the margin of that mode: 2865 x 1.08 = 3094 reaches 3060
    t = orders.table(full([382.0], [329.0], change=0.08), exc(**e))
    assert t["working"][0]["state"] == "blocked" and t["margins"][0] == {"mode": 1, "support": "stiff", "margin_pct": pytest.approx(8.0), "mesh_pct": pytest.approx(8.0)}
    assert pair(t, 1, 8)["stiff_rpm"] * 1.08 == pytest.approx(3094.2) and any(a <= 3094.2 <= b for a, b in ranges(t, "blocked"))
    # a change smaller than the typed margin does not shrink it
    assert orders.table(full([382.0], [329.0], change=0.01), exc(margin_pct=5, **e))["margins"][0]["margin_pct"] == 5.0

    t = orders.table(B, exc(margin_pct=10, **e))
    w = t["working"][0]
    assert w["state"] == "blocked" and {"mode": 1, "order": 8} in w["made_by"]
    assert w["nearest"]["order"] == 8 and w["nearest"]["rpm"] == pytest.approx(2865.0)
    assert any(a <= 3060 <= b for a, b in ranges(t, "blocked")) and max(b for _a, b in ranges(t, "blocked")) >= 3151.5   # 2865 x 1.1 reaches it


def test_orders_can_be_switched_off():
    e = exc(rpm_max=3200, working=[3060], off=[8])
    assert e["off"] == [8.0]
    t = orders.table(B, e)
    assert t["orders"] == [2.0, 4.0, 6.0] and t["off"] == [8.0]
    assert not any(p["order"] == 8 for p in t["pairs"]) and [r["order"] for r in t["by_order"]] == [2.0, 4.0, 6.0]
    assert [(r["state"], round(r["from"], 2), r["to"]) for r in t["bands"]] == [("close", 2961.0, 3200.0)]     # order 6 soft crossing 3290 x 0.9
    assert t["clear"] == [{"from": 800.0, "to": pytest.approx(2961.0), "rpm": [800, 2960]}]
    assert t["working"][0]["state"] == "close" and t["working"][0]["nearest"]["order"] == 6
    # the modes needed follow the orders that are on: 6 x 3200 / 60 = 320 Hz, not 8 x 3200 / 60 = 426.7; with the band of 10 % "close" below a mode
    assert t["needed_hz"] == pytest.approx(320.0 / 0.9) and t["enough"] is True
    assert orders.table(B, exc(rpm_max=3200, working=[3060]))["needed_hz"] == pytest.approx(8 * 3200 / 60 / 0.9)


def test_zero_margin_has_no_blocked_range_but_a_crossing_still_blocks():
    t = orders.table(full([100.0]), exc(orders=[2, 3], rpm_max=3500, working=[1000, 2000, 2500]))
    assert ranges(t, "blocked") == [] and ranges(t, "support") == []
    assert [(round(a, 2), round(b, 2)) for a, b in ranges(t, "close")] == [(1800.0, 2200.0), (2700.0, 3300.0)]
    assert [(round(c["from"], 2), round(c["to"], 2)) for c in t["clear"]] == [(800.0, 1800.0), (2200.0, 2700.0), (3300.0, 3500.0)]
    assert [w["state"] for w in t["working"]] == ["clear", "blocked", "clear"]
    # one rpm beside a crossing is never "clear" at margin 0
    for rpm in (1999, 2001, 2999, 3001):
        assert orders.table(full([100.0]), exc(orders=[2, 3], rpm_max=3500, working=[rpm]))["working"][0]["state"] == "close"
    assert t["working"][1]["made_by"] == [{"mode": 1, "order": 3}] and t["working"][1]["nearest"]["distance_pct"] == 0.0


def test_blocked_wins_over_the_support_and_ranges_are_joined_and_cut():
    # one pair, soft 100 / stiff 150 Hz, order 2: crossings 3000 and 4500, margin 10 %: blocked 2700-3300 and 4050-4950, support between
    t = orders.table(full([150.0], [100.0]), exc(orders=[2], rpm_min=1000, rpm_max=4600, working=[2800, 3600, 4400, 1500], margin_pct=10))
    assert [(r["state"], round(r["from"], 2), round(r["to"], 2)) for r in t["bands"]] == [("blocked", 2700.0, 3300.0), ("support", 3300.0, 4050.0), ("blocked", 4050.0, 4600.0)]
    assert [w["state"] for w in t["working"]] == ["clear", "blocked", "support", "blocked"]
    assert [(round(r["from"], 2), round(r["to"], 2)) for r in t["clear"]] == [(1000.0, 2700.0)]
    row = order_row(t, 2)
    assert [(r["mode"], round(r["from"]), round(r["to"])) for r in row["blocked"]] == [(1, 2700, 3300), (1, 4050, 4600)]
    assert [(round(r["from"]), round(r["to"])) for r in row["support"]] == [(3300, 4050)]
    # a working speed in two overlapping spans takes the stronger state
    t = orders.table(full([150.0], [100.0]), exc(orders=[1.5, 2], rpm_max=9000, working=[3800], margin_pct=10))
    assert t["working"][0]["state"] == "blocked" and any(a <= 3800 <= b for a, b in ranges(t, "blocked"))   # in the support span of order 2 and in the margin of order 1.5


def test_half_orders_and_the_rule_of_a_crossing():
    e = exc(orders=[0.5, 1.5, 2], rpm_max=6000, working=[4000])
    assert e["orders"] == [0.5, 1.5, 2.0]
    t = orders.table(full([100.0]), e)
    assert pair(t, 1, 1.5)["stiff_rpm"] == pytest.approx(60 * 100 / 1.5)
    assert pair(t, 1, 0.5)["stiff_rpm"] == pytest.approx(12000.0)
    assert t["working"][0]["nearest"]["order"] == 1.5 and t["working"][0]["nearest"]["rpm"] == pytest.approx(4000.0)
    assert t["working"][0]["state"] == "blocked"                               # a line, no margin: the speed sits exactly on it


def test_margin_widens_a_line_into_a_band():
    t = orders.table(full([100.0]), exc(orders=[2], rpm_max=6000, working=[2800, 3100], margin_pct=10))
    assert [(round(r["from"], 2), round(r["to"], 2)) for r in t["clear"]] == [(800.0, 2700.0), (3300.0, 6000.0)]
    assert ranges(t, "blocked")[0] == pytest.approx((2700.0, 3300.0))
    assert [w["state"] for w in t["working"]] == ["blocked", "blocked"]
    t = orders.table(full([100.0]), exc(orders=[2], rpm_max=6000, working=[2600, 3400], margin_pct=10))
    assert [w["state"] for w in t["working"]] == ["clear", "clear"]


def test_one_set_only_has_no_support_state():
    one = {"stiff": [382.0, HIGH], "stiff_coarse": [382.0, HIGH]}
    t = orders.table(one, exc(rpm_max=3200, working=[3060]))
    assert t["two_supports"] is False and pair(t, 1, 8)["soft_rpm"] is None
    assert not any(r["state"] == "support" for r in t["bands"])
    n = t["working"][0]["nearest"]
    assert n["support"] == "stiff" and n["between"] is False and t["working"][0]["state"] == "close"
    t = orders.table(one, exc(rpm_max=3200, working=[3060], margin_pct=10))
    assert t["working"][0]["state"] == "blocked" and not any(r["state"] in ("support", "close") for r in t["bands"])


def test_the_modes_are_paired_by_their_number():
    t = orders.table(full([300.0, 600.0], [200.0, 500.0]), exc(orders=[4], rpm_max=9000, working=[3000]))
    assert (pair(t, 1, 4)["soft_rpm"], pair(t, 1, 4)["stiff_rpm"]) == pytest.approx((3000.0, 4500.0))
    assert (pair(t, 2, 4)["soft_rpm"], pair(t, 2, 4)["stiff_rpm"]) == pytest.approx((7500.0, 9000.0))
    assert [(r["mode"], r["from"], r["to"]) for r in order_row(t, 4)["support"]] == [(1, pytest.approx(3000.0), pytest.approx(4500.0)), (2, pytest.approx(7500.0), pytest.approx(9000.0))]
    # a soft value above the stiff one is still one span
    t = orders.table(full([200.0], [300.0]), exc(orders=[4], rpm_max=9000, working=[3500]))
    assert t["working"][0]["state"] == "support"


def test_only_the_modes_that_were_computed_are_known():
    e = exc(orders=[2, 8], rpm_max=3600, working=[3000])                                      # 8 x 3600 / 60 = 480 Hz, 480 / 0.9 = 533.3 are needed
    t = orders.table(full([300.0, 540.0], [250.0, 450.0], high=False), e)
    assert t["known_to_hz"] == 450.0 and t["needed_hz"] == pytest.approx(480 / 0.9) and t["enough"] is False
    assert t["missing"] == [{"what": "modes", "known_hz": 450.0, "needed_hz": pytest.approx(480 / 0.9), "limit": False}]
    assert t["verified_rpm"] == 3037                                                              # 60 x 450 / 8 x 0.9 = 3037.5: the last whole speed
    t = orders.table(full([300.0, 540.0], [250.0, 534.0], high=False), e)
    assert t["enough"] is True and t["missing"] == [] and t["verified_rpm"] == 3600
    # F / (1 - m), not F (1 + m): with 20 % a mode at 480 x 1.2 = 576 Hz is not enough, 600 Hz is
    e = exc(orders=[2, 8], rpm_max=3600, working=[3000], margin_pct=20)
    assert orders.needed_hz(e) == pytest.approx(600.0)
    assert orders.table(full([590.0], high=False), e)["enough"] is False and orders.table(full([600.0], high=False), e)["enough"] is True
    # the difference between the meshes widens the band of the modes nobody computed
    assert orders.needed_hz(e, 0.25) == pytest.approx(480 / (0.75 * 0.8))
    assert orders.table(full([600.0], change=0.25, high=False), e)["enough"] is False


# ── what "clear" needs ─────────────────────────────────────────────────────────────────────────────────────────────

def test_no_clear_speed_above_what_was_computed():
    """One mode at 100 Hz, order 2, 6000 rpm: a mode at 200 Hz that nobody computed would be hit exactly."""
    e = exc(orders=[2], rpm_min=1000, rpm_max=7000, working=[2000, 6000], margin_pct=10)
    t = orders.table(full([100.0], high=False), e)
    assert [w["state"] for w in t["working"]] == ["clear", "unknown"] and t["missing"][0]["what"] == "modes"
    assert t["verified_rpm"] == pytest.approx(2700.0) and max(c["to"] for c in t["clear"]) <= 2700.0 + 1e-9
    assert ranges(t, "unknown") == [(pytest.approx(3300.0), 7000.0)]
    assert [w["state"] for w in orders.table(full([100.0, 200.0]), e)["working"]] == ["clear", "blocked"]        # the mode computed: the exact hit


@pytest.mark.parametrize("change,what", [
    ({"soft": None, "soft_coarse": None}, "support"),
    ({"stiff_coarse": None}, "mesh"),
    ({"soft_coarse": []}, "mesh"),
    ({"soft_coarse": [None, None]}, "mesh"),
    ({"same_mesh": True}, "same_mesh"),
])
def test_nothing_is_clear_without_two_supports_and_two_different_meshes(change, what):
    e = exc(orders=[2], rpm_max=7000, working=[2000, 3000, 6000], margin_pct=10)
    assert [w["state"] for w in orders.table(full([100.0]), e)["working"]] == ["clear", "blocked", "clear"]
    t = orders.table({**full([100.0]), **change}, e)
    assert [w["state"] for w in t["working"]] == ["unknown", "blocked", "unknown"]                # a crossing that was found stays one
    assert t["clear"] == [] and [q["what"] for q in t["missing"]] == [what] and t["enough"] is False and t["verified_rpm"] == 0
    assert not any(r["state"] == "clear" for r in t["bands"]) and ranges(t, "unknown")[0][0] == 800.0


def test_a_mode_that_was_not_compared_ends_what_is_known():
    s = full([100.0, 200.0])
    s["soft_coarse"] = [100.0]                                                                      # mode 2 of the soft support has one mesh only
    t = orders.table(s, exc(orders=[2], rpm_max=7000, working=[2000, 5000], margin_pct=10))
    assert t["known_to_hz"] == 100.0 and [w["state"] for w in t["working"]] == ["clear", "unknown"]
    assert next(m for m in t["margins"] if m["support"] == "soft" and m["mode"] == 2)["mesh_pct"] is None


def test_a_mode_of_one_list_only_is_kept_as_a_crossing():
    e = exc(orders=[2], rpm_max=9000, working=[6000, 7500], margin_pct=5)
    t = orders.table({"stiff": [100.0], "stiff_coarse": [100.0], "soft": [90.0, 200.0], "soft_coarse": [90.0, 200.0]}, e)
    assert pair(t, 2, 2) == {"mode": 2, "order": 2.0, "stiff_rpm": None, "soft_rpm": 6000.0}
    assert t["working"][0]["state"] == "blocked" and t["working"][0]["made_by"] == [{"mode": 2, "order": 2.0}] and t["working"][1]["state"] == "unknown"
    t = orders.table({"stiff": [100.0, 250.0], "stiff_coarse": [100.0, 250.0], "soft": [90.0], "soft_coarse": [90.0]}, e)
    assert pair(t, 2, 2)["stiff_rpm"] == 7500.0 and t["working"][1]["state"] == "blocked" and t["modes"] == 2


def test_the_margin_holds_the_result_of_both_meshes_on_each_support():
    """Coarse 100, fine 80 Hz: 20 % of the coarse value would end at 96 and leave the coarse result out."""
    s = full([80.0])
    s["soft_coarse"] = [100.0, HIGH]
    t = orders.table(s, exc(orders=[1], rpm_max=9000, working=[6000], margin_pct=5))
    m = {q["support"]: q for q in t["margins"] if q["mode"] == 1}
    assert m["soft"]["mesh_pct"] == pytest.approx(25.0) and m["stiff"]["margin_pct"] == 5.0        # each support has its own
    assert ranges(t, "blocked") == [(pytest.approx(3600.0), pytest.approx(6300.0))] and t["working"][0]["state"] == "blocked"
    s = full([80.0])
    s["soft_coarse"] = [64.0, HIGH]                                                                  # the coarse mesh may also lie lower
    assert ranges(orders.table(s, exc(orders=[1], rpm_max=9000, margin_pct=5)), "blocked")[0] == pytest.approx((3648.0, 5760.0))


@pytest.mark.parametrize("coarse", [25.0, 20.0, 1.0])
def test_meshes_a_hundred_per_cent_apart_prove_nothing(coarse):
    """Both supports fine 10, coarse 25 Hz: a mode nobody computed may lie anywhere, so nothing outside the known crossings is clear."""
    hz = {"stiff": [10.0, 10000.0], "soft": [10.0, 10000.0], "stiff_coarse": [coarse, 10000.0], "soft_coarse": [coarse, 10000.0]}
    t = orders.table(hz, exc(orders=[1], rpm_min=100, rpm_max=12000, working=[600, 6000], margin_pct=10))
    if coarse < 10:                                                # 90 % apart is still a number: the need is ten times as high, and 10000 Hz cover it
        assert t["enough"] is True and t["needed_hz"] == pytest.approx(200 / (0.1 * 0.9))
        return
    assert t["enough"] is False and t["clear"] == [] and t["verified_rpm"] == 0 and t["needed_hz"] is None
    assert [w["state"] for w in t["working"]] == ["blocked", "unknown"]
    assert t["missing"] == [{"what": "apart", "mesh_pct": pytest.approx(100 * (coarse / 10 - 1))}]
    assert json.loads(json.dumps(t, allow_nan=False)) == t


def test_a_clear_range_never_holds_the_end_of_a_band():
    """100 Hz, order 2, 10 %: the band begins exactly at 2700, the end of the range.  2700 is blocked, so clear ends at 2699."""
    e = dict(orders=[2], rpm_min=1000, margin_pct=10)
    t = orders.table(full([100.0]), exc(rpm_max=2700, working=[2699, 2700], **e))
    assert [w["state"] for w in t["working"]] == ["clear", "blocked"] and [c["rpm"] for c in t["clear"]] == [[1000, 2699]]
    t = orders.table(full([100.0]), exc(rpm_max=6000, working=[3300, 3301], **e))
    assert [w["state"] for w in t["working"]] == ["blocked", "clear"] and [c["rpm"] for c in t["clear"]] == [[1000, 2699], [3301, 6000]]
    # a band that ends where the range begins; an end that is no whole number; no whole number left
    assert orders.table(full([100.0]), exc(rpm_max=6000, working=[4000], **{**e, "rpm_min": 3300}))["clear"][0]["rpm"] == [3301, 6000]
    assert orders.table(full([80.5]), exc(rpm_max=2300, working=[2000], **e))["clear"][0]["rpm"] == [1000, 2173]
    assert orders.table(full([100.0]), exc(rpm_max=2700, working=[2699.5], **{**e, "rpm_min": 2699.2}))["clear"][0]["rpm"] is None
    # every whole speed of a clear range has the state "clear", its neighbours have not
    for hz in ([317.0], [100.0], [90.0, 111.1]):
        t = orders.table(full(hz, [f * 0.8 for f in hz], change=0.03), exc(margin_pct=7))
        for a, b in (c["rpm"] for c in t["clear"] if c["rpm"]):
            look = [r for r in (a - 1, a, b, b + 1) if 800 <= r <= 3683]
            state = {w["rpm"]: w["state"] for w in orders.table(full(hz, [f * 0.8 for f in hz], change=0.03), exc(margin_pct=7, working=look))["working"]}
            assert state[a] == state[b] == "clear" and all(state[r] != "clear" for r in look if r in (a - 1, b + 1))


def test_a_limit_that_was_computed_is_never_rounded_up():
    """The modes cover 400009.99999 rpm: 400010 is not known, so it is neither printed as clear nor clear as a working speed."""
    f = 400009.99999 / (0.75 * 0.9) / 60                                # the first mode differs by 25 % between the meshes, the margin is 10 %
    e = exc(orders=[1], rpm_min=1000, rpm_max=900000, working=[400009, 400010], margin_pct=10)
    t = orders._stored(orders.table({**full([1.0, f], high=False), "stiff_coarse": [1.25, f]}, e))
    assert t["verified_rpm"] == 400009 and t["clear"][-1]["rpm"][1] == 400009 and [w["state"] for w in t["working"]] == ["clear", "unknown"]


def test_every_printed_end_of_a_clear_range_is_clear_as_a_working_speed():
    """Random tables: any frequencies, mesh differences, margins, orders, ranges with broken ends and numbers of modes."""
    rnd, seen = random.Random(1377), {"clear": 0, "short": 0}
    for _ in range(1500):
        n, top = rnd.randint(1, 5), 10 ** rnd.uniform(1.5, 5)
        stiff = sorted(rnd.uniform(0.02, 1.5) * top for _k in range(n))
        soft = [f * rnd.uniform(0.6, 1.0) for f in stiff]
        near = lambda v: [f * (1 + rnd.choice([0, 0.03, 0.2]) * rnd.uniform(-1, 1)) for f in v]
        s = {"stiff": stiff, "soft": soft, "stiff_coarse": near(stiff), "soft_coarse": near(soft)}
        lo = rnd.choice([round(top * 0.5), round(top * rnd.uniform(0.1, 2), 3)]) or 1
        hi = rnd.choice([round(lo * 20), round(lo * rnd.uniform(1.0001, 40), 3)])
        if hi <= lo or hi > 1e6:
            continue
        kw = dict(orders=rnd.sample([0.5, 1, 1.5, 2, 3, 4, 8], rnd.randint(1, 3)), rpm_min=lo, rpm_max=hi, margin_pct=rnd.choice([0, 3, 10, 25]))
        t = orders._stored(orders.table(s, orders.clean({**kw, "working": [hi]})))
        ends = sorted({r for c in t["clear"] if c["rpm"] for r in c["rpm"]})
        assert all(isinstance(r, int) and lo <= r <= hi for r in ends)
        for k in range(0, len(ends), orders.MAX_WORKING):
            again = orders.table(s, orders.clean({**kw, "working": ends[k:k + orders.MAX_WORKING]}))
            assert [w["state"] for w in again["working"]] == ["clear"] * len(again["working"]), (s, kw, ends)
        seen["clear"] += len(ends)
        seen["short"] += bool(t["missing"])
    assert seen["clear"] > 500 and seen["short"] > 200


HZ = lambda *v: [{"hz": f} for f in v]


@pytest.mark.parametrize("result", [
    {"fine": {"modes": []}}, {}, {"fine": None}, {"fine": {}}, None, [], {"fine": {"modes": [{"share": []}]}}, {"fine": {"modes": [None]}},
    {"fine": {"modes": HZ(None)}}, {"fine": {"modes": HZ(float("nan"))}}, {"fine": {"modes": HZ(100.0)}, "soft": {"modes": [{}]}}, {"fine": {"modes": HZ(100.0)}, "coarse": []},
])
def test_a_stored_result_without_modes_or_a_damaged_one_says_so(result):
    if result == {"fine": {"modes": HZ(100.0)}, "coarse": []}:             # an empty part is a part that is missing, not a damaged one
        assert orders.has_modes(result)
        return
    t = orders.from_result(result, exc())
    assert orders.has_modes(result) is False and t["missing"] == [{"what": "no_modes"}] and t["clear"] == [] and t["enough"] is False
    assert [w["state"] for w in t["working"]] == ["unknown"] and t["working"][0]["nearest"] is None and json.loads(json.dumps(t, allow_nan=False)) == t


def test_the_band_keeps_the_typed_margin_round_both_mesh_values():
    """Fine 80, coarse 100 Hz: 105 Hz lies 5 % above the coarse value, so it is not clear.  The band goes from 60 (80 less the difference) to 110."""
    s = {"stiff": [80.0, HIGH], "soft": [80.0, HIGH], "stiff_coarse": [100.0, HIGH], "soft_coarse": [100.0, HIGH]}
    t = orders.table(s, exc(orders=[1], rpm_max=9000, working=[6300, 6601], margin_pct=10))
    assert ranges(t, "blocked") == [(pytest.approx(3600.0), pytest.approx(6600.0))] and [w["state"] for w in t["working"]] == ["blocked", "clear"]
    s = {"stiff": [100.0, HIGH], "soft": [100.0, HIGH], "stiff_coarse": [80.0, HIGH], "soft_coarse": [80.0, HIGH]}      # the coarse one lower
    t = orders.table(s, exc(orders=[1], rpm_max=9000, margin_pct=10))
    assert ranges(t, "blocked") == [(pytest.approx(4320.0), pytest.approx(7200.0))]
    t = orders.table(s, exc(orders=[1], rpm_max=9000, margin_pct=2))                                                   # "close" is measured the same way
    assert ranges(t, "blocked") == [(pytest.approx(4704.0), pytest.approx(7200.0))] and ranges(t, "close")[0] == pytest.approx((4320.0, 4704.0))


def test_the_shown_distance_and_the_margin_are_of_the_same_number():
    t = orders.table(full([100.0]), exc(orders=[2], rpm_max=6000, working=[2700, 3300], margin_pct=10))
    assert [w["state"] for w in t["working"]] == ["blocked", "blocked"]
    assert [w["nearest"]["distance_pct"] for w in t["working"]] == pytest.approx([10.0, 10.0])
    t = orders.table(full([100.0]), exc(orders=[2], rpm_max=6000, working=[2699, 3301], margin_pct=10))
    assert [w["state"] for w in t["working"]] == ["clear", "clear"] and all(w["nearest"]["distance_pct"] > 10 for w in t["working"])


def test_the_crossing_that_is_named_is_one_that_made_the_state():
    # 3500 rpm lies between the crossings of mode 1 (2985 and 4755) and within 10 % of the soft crossing of mode 2 (3600): blocked by mode 2
    w = orders.table(full([317.0, 350.0], [199.0, 240.0]), exc(orders=[4], working=[3500], margin_pct=10))["working"][0]
    assert w["state"] == "blocked" and w["made_by"] == [{"mode": 2, "order": 4.0}] and (w["nearest"]["mode"], w["nearest"]["support"]) == (2, "soft")


def test_at_the_limit_of_modes_the_rest_is_not_known():
    n = orders.MAX_MODES
    t = orders.table(full([100.0 + k for k in range(n)], high=False), exc(orders=[2], rpm_max=9000, working=[8000], margin_pct=10))
    assert t["missing"][0]["limit"] is True and t["working"][0]["state"] == "unknown"


def test_the_orders_that_were_not_entered_are_named():
    assert orders.table(A, exc())["not_entered"] == [0.5, 1.0, 1.5, 2.5]
    assert orders.table(A, exc(orders=[0.5, 1, 1.5, 2, 2.5, 4]))["not_entered"] == []
    assert orders.clean({"rpm_min": 800, "rpm_max": 3200, "working": [3000], "orders": ORDERS})["orders"] == [2.0, 4.0, 6.0, 8.0]


def test_how_a_mode_moves_is_the_rule_of_the_page():
    assert orders.mode_moves([0.9, 0, 0, 0, 0, 0]) == ("along", "X")
    assert orders.mode_moves([0, 0, 0, 0, 0, 0.7]) == ("turns", "Z")
    assert orders.mode_moves([0.3, 0, 0, 0, 0.5, 0.0]) == ("tilts", "Y")
    assert orders.mode_moves([0.05] * 6) == ("local", "")
    assert orders.mode_moves(None) == ("local", "")


def test_the_table_is_plain_json():
    t = orders.table(full([317.0], [199.0]), exc())
    assert json.loads(json.dumps(t)) == t


# ── the checks of the input ────────────────────────────────────────────────────────────────────────────────────────

def test_the_excitation_is_cleaned():
    e = orders.clean({"name": " Diesel\n", "orders": [8, 2, 4, 4, 6], "rpm_min": "800", "rpm_max": 3200, "working": [3060, 3000, 3000]})
    assert e == {"name": "Diesel", "orders": [2.0, 4.0, 6.0, 8.0], "off": [], "rpm_min": 800.0, "rpm_max": 3200.0, "working": [3000.0, 3060.0], "margin_pct": 10.0}
    assert orders.clean(None) is None


@pytest.mark.parametrize("change,text", [
    ({"orders": []}, "at least one order"),
    ({"orders": "2"}, "at least one order"),
    ({"orders": [0]}, "outside of what"),
    ({"orders": [-2]}, "outside of what"),
    ({"orders": ["x"]}, "number is missing"),
    ({"orders": list(range(1, 26))}, "at most 24"),
    ({"rpm_min": 3683}, "lowest speed must be below"),
    ({"rpm_min": 0}, "outside of what"),
    ({"rpm_max": None}, "number is missing"),
    ({"working": []}, "at least one speed"),
    ({"working": [799]}, "between the lowest and the highest"),
    ({"working": [3684]}, "between the lowest and the highest"),
    ({"working": list(range(1000, 3300, 100))}, "at most 12"),
    ({"margin_pct": -1}, "Margin"),
    ({"margin_pct": 51}, "Margin"),
    ({"margin_pct": "x"}, "number is missing"),
    ({"off": [3]}, "must be among the orders"),
    ({"off": [2, 4, 6, 8]}, "At least one order must stay on"),
    ({"off": 8}, "list of orders"),
    ({"off": ["x"]}, "number is missing"),
])
def test_a_wrong_excitation_is_named(change, text):
    raw = {"orders": ORDERS, "rpm_min": 800, "rpm_max": 3683, "working": [3000], **change}
    with pytest.raises(setup.SetupError, match=text):
        orders.clean(raw)
    with pytest.raises(setup.SetupError, match=text):
        setup.clean({"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": [0]}], "modes": 2, "excitation": raw}, BOX)


# ── the set-up ─────────────────────────────────────────────────────────────────────────────────────────────────────

def base(**kw):
    return {"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": [0], "k": [1e5, 1e5, 2e5]}], "modes": 3, **kw}


def test_a_set_up_without_an_excitation_is_what_it_was():
    plain = setup.clean(base(), BOX)
    assert set(plain) == {"schema", "bodies", "supports", "joints", "loads", "masses", "cases", "modes", "mesh", "power_w"}
    assert "k_soft" not in plain["supports"][0]
    assert setup.clean(base(excitation=None), BOX) == plain
    assert setup.clean(base(supports=[{"kind": "fixed", "faces": [0], "k": [1e5, 1e5, 2e5], "k_soft": None}]), BOX) == plain
    # with an excitation the rest is unchanged, the key is added
    with_e = setup.clean(base(excitation={"orders": ORDERS, "rpm_min": 800, "rpm_max": 3200, "working": [3000]}), BOX)
    assert {k: v for k, v in with_e.items() if k != "excitation"} == plain
    assert with_e["excitation"]["margin_pct"] == 10.0
    json.dumps(with_e)


def test_the_soft_stiffness():
    e = {"orders": ORDERS, "rpm_min": 800, "rpm_max": 3200, "working": [3000]}
    st = setup.clean(base(excitation=e, supports=[{"kind": "fixed", "faces": [0], "k": [1e5, 1e5, 2e5], "k_soft": [5e4, 5e4, 2e5]}]), BOX)
    assert st["supports"][0]["k_soft"] == [5e4, 5e4, 2e5]
    # no k: rigid is the stiff one, any soft stiffness is allowed
    st = setup.clean(base(excitation=e, supports=[{"kind": "fixed", "faces": [0], "k_soft": [5e4, 5e4, 2e5]}]), BOX)
    assert "k" not in st["supports"][0] and st["supports"][0]["k_soft"] == [5e4, 5e4, 2e5]
    with pytest.raises(setup.SetupError, match="with an engine or drive"):
        setup.clean(base(supports=[{"kind": "fixed", "faces": [0], "k": [1e5, 1e5, 2e5], "k_soft": [5e4, 5e4, 2e5]}]), BOX)
    for soft, text in (([2e5, 5e4, 2e5], "not be above"), ([1e5, 1e5, 2e5], "the same as the stiffness"), ([0, 0, 0], "holds nothing"), ([-1, 1, 1], "outside of what"), ([1, 2], "three stiffnesses")):
        with pytest.raises(setup.SetupError, match=text):
            setup.clean(base(excitation=e, supports=[{"kind": "fixed", "faces": [0], "k": [1e5, 1e5, 2e5], "k_soft": soft}]), BOX)


def test_an_excitation_needs_modes():
    e = {"orders": ORDERS, "rpm_min": 800, "rpm_max": 3200, "working": [3000]}
    raw = base(excitation=e, modes=0, loads=[{"kind": "force", "faces": [0], "vector": [0, 0, 1.0]}])
    with pytest.raises(setup.SetupError, match="need natural modes"):
        setup.clean(raw, BOX)


def test_switched_off_orders_are_cleaned():
    e = orders.clean({"orders": [8, 2, 4], "off": [8, 8, 2], "rpm_min": 800, "rpm_max": 3200, "working": [3000]})
    assert e["off"] == [2.0, 8.0] and e["orders"] == [2.0, 4.0, 8.0]
    assert orders.clean({"orders": [2], "rpm_min": 800, "rpm_max": 3200, "working": [3000], "off": None})["off"] == []     # the key is always there
    assert orders.on_orders(e) == [4.0]


def test_the_texts_exist_in_both_languages():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2] / "web" / "src" / "locales"
    en, zh = (json.loads((root / l / "structural.json").read_text(encoding="utf-8")) for l in ("en", "zh-CN"))
    assert list(en["orders"]) == list(zh["orders"]) and set(en["missing"]) == set(zh["missing"])
    assert len(en["orders"]["ordersTip"].split()) <= 350 and len(en["orders"]["cardTip"].split()) <= 350


def test_a_bolt_seat_is_drawn_in_the_flat_face_itself():
    """An edge written 1.2e-5 mm off its face (seen in a real STEP) left the ring beside the face, and every seat was lost on the mesh."""
    from motor_ai_sim.structural import setup

    def geometry(z):
        wall = {"type": "cylinder", "body": 0, "radius": 5.0, "point": [30.0, 0, 0], "axis": [0, 0, 1.0], "ends": [{"plane": 1, "centre": [30.0, 0.0, z], "normal": [0.0, 0.0, -1.0]}]}
        return {"faces": [wall, {"type": "plane", "body": 0, "centre": [0.0, 0.0, 10.0], "normal": [0.0, 0.0, -1.0]}]}
    s = {"supports": [{"kind": "bolts", "name": "B", "faces": [0], "hold": "seat", "end": 0, "seat_d": 20.0}]}
    assert setup.seats(s, geometry(10.000012))[0]["centre"] == pytest.approx([30.0, 0.0, 10.0], abs=1e-12)
    far = geometry(10.1)                                             # a tenth of a millimetre is another place, not a rounding
    assert setup.seats(s, far)[0]["centre"] is far["faces"][0]["ends"][0]["centre"]
    exact = geometry(10.0)
    assert setup.seats(s, exact)[0]["centre"] is exact["faces"][0]["ends"][0]["centre"]            # nothing is touched when it lies in the face


def test_close_never_overlaps_blocked_or_support_and_has_its_own_list_per_order():
    t = orders.table(full([150.0], [100.0]), exc(orders=[2], rpm_min=1000, rpm_max=6000, working=[2600, 3400, 4700, 5100], margin_pct=5))
    # crossings 3000 and 4500; blocked 2850-3150 and 4275-4725; support 3150-4275; close 2700-3300 and 4050-4950 outside those
    got = [(r["state"], round(r["from"], 2), round(r["to"], 2)) for r in t["bands"]]
    assert got == [("close", 2700.0, 2850.0), ("blocked", 2850.0, 3150.0), ("support", 3150.0, 4275.0), ("blocked", 4275.0, 4725.0), ("close", 4725.0, 4950.0)]
    assert [w["state"] for w in t["working"]] == ["clear", "support", "blocked", "clear"]
    assert [(round(c["from"], 2), round(c["to"], 2)) for c in t["clear"]] == [(1000.0, 2700.0), (4950.0, 6000.0)]
    row = order_row(t, 2)
    assert [(round(r["from"], 2), round(r["to"], 2)) for r in row["close"]] == [(2700.0, 2850.0), (4725.0, 4950.0)]
    assert not any(r["from"] < b["to"] and b["from"] < r["to"] for r in row["close"] for b in row["blocked"] + row["support"])
    # a margin of 10 or more leaves no close range at all
    assert order_row(orders.table(full([150.0], [100.0]), exc(orders=[2], rpm_max=6000, margin_pct=10)), 2)["close"] == []


def test_both_meshes_are_taken_from_the_stored_modes():
    hz = lambda *v: [{"hz": f} for f in v]
    result = {"fine": {"modes": hz(382.0, 900.0)}, "coarse": {"modes": hz(382.0 * 1.08, 900.0)}, "same_mesh": False,
              "soft": {"modes": hz(329.0, 800.0), "coarse": hz(329.0 * 1.02, 800.0)}}
    t = orders.from_result(result, exc(rpm_max=3200, working=[3060]))
    assert [(m["support"], m["mesh_pct"]) for m in t["margins"]] == [("stiff", pytest.approx(8.0)), ("stiff", 0.0), ("soft", pytest.approx(2.0)), ("soft", 0.0)]
    assert t["working"][0]["state"] == "blocked" and t["enough"] is True
    del result["soft"]                                               # a run of before the engine was entered: one support
    t = orders.from_result(result, exc(rpm_max=3200, working=[1000]))
    assert t["working"][0]["state"] == "unknown" and t["missing"] == [{"what": "support"}] and t["clear"] == []
    result["same_mesh"] = True
    assert [q["what"] for q in orders.from_result(result, exc())["missing"]] == ["support", "same_mesh"]


def test_the_report_rounds_a_range_to_keep_away_from_outward():
    report = pytest.importorskip("motor_ai_sim.structural.report")
    assert report._outside({"from": 2173.5, "to": 3000.1}) == "2173 - 3001"
