"""Added heat at the rim of a bearing holder: the node its coolant jacket wets."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from motor_ai_sim import thermal_added_heat as ah
from tests.test_thermal_added_heat_zero_regression import (  # noqa: F401
    _FAST, _hot_housing_map, _real_em_map)
from tests.test_thermal_routes import GEO_30MM

_HOLDER = {"contact_core_mm2": 60.0, "film_area_mm2": 600.0, "char_len_mm": 24.0,
           "coolant_area_mm2": 150.0,
           "arm_segments_mm": [[4.0, 40.0], [4.0, 30.0]]}
_WET = {"holder": _HOLDER}
_DRY = {"holder": {**_HOLDER, "coolant_area_mm2": 0.0}}


def _solve(monkeypatch, *, rear=_WET, **over):
    """One field solve of the small machine with two bearings of known holders."""
    from motor_ai_sim import mech_losses as ml
    from motor_ai_sim.routes import thermal as th
    assignment = {"A": {"card": "618/8-2Z"}, "B": {"card": "618/8-2Z"},
                  "lubrication": "grease", "preload_n": 0,
                  "temp_source": "manual", "temp_c": 59,
                  "thermal_path": {"A": _WET, "B": rear}}

    def mech(geo_ov, *, rpm, bearing_temp_c=None, **_kw):
        return {"has_any": True, "has_bearings": True, "P_bearings_W": 0.1,
                "P_windage_gap_W": 0.0, "P_windage_faces_W": 0.0,
                "per_end_W": {"A": 0.05, "B": 0.05}, "windage": None,
                "mech": {"bearings": [{"end": e, "F_r_N": 0.2, "P_W": 0.05}
                                      for e in "AB"]},
                "bearing_temp_c": 59.0, "bearing_temp_source": "manual",
                "assignment": dict(assignment), "note": "synthetic assignment"}

    monkeypatch.setattr(ml, "machine_bearings",
                        lambda die=None, cfg=None: (dict(assignment), "synthetic",
                                                    "test"))
    monkeypatch.setattr(th, "_resolve_mech_losses", mech)
    th._FIELD_CACHE.clear()
    return th.solve_thermal_field(**{
        **_FAST, "geo": json.dumps(GEO_30MM), "ambient_temp": 40.0,
        "cooling_mode": "manual", "h_conv": 1200.0, "frame": "housed",
        "bore_mode": "none", "heat_path": "none", "bearing_node": "auto", **over})


def _heat(into, watts=5.0, name="named source"):
    return [{"name": name, "W": watts, "into": into}]


def _end(res, end):
    return next(e for e in res["cooling"]["bearing_node"]["ends"]
                if e["end"] == end)


@pytest.mark.parametrize("side,end,other", [("front", "A", "B"),
                                            ("rear", "B", "A")])
def test_rim_heat_warms_its_own_rim_and_leaves_the_bearing_cooler_than_seat_heat(
        side, end, other, _real_em_map, monkeypatch):
    base = _solve(monkeypatch)
    rim = _solve(monkeypatch, added_heat=_heat("holder_rim_" + side))
    seat = _solve(monkeypatch, added_heat=_heat("bearing_cover_" + side))
    b, r, s = (_end(x, end) for x in (base, rim, seat))
    assert r["holder_rim_c"] > b["holder_rim_c"] + 1.0
    assert r["holder_c"] > b["holder_c"]
    assert s["holder_c"] > r["holder_c"] + 1.0
    # the other holder is warmed through the core only
    rise = r["holder_rim_c"] - b["holder_rim_c"]
    assert _end(rim, other)["holder_rim_c"] - _end(base, other)["holder_rim_c"] < 0.5 * rise

    # that end's own balance: everything put into the holder leaves it, what the air inside brings with it
    air = next(e for e in rim["cooling"]["inside_air"]["ends"] if e["end"] == end)
    assert (r["shaft_to_bearing_W"] + r["stator_to_holder_W"] + r["friction_W"] + 5.0 + air["to_covers_W"]
            == pytest.approx(r["holder_to_air_W"] + r["holder_to_coolant_W"],
                             abs=2e-3))
    budget = rim["cooling"]["heat_budget"]
    assert budget["added_heat_W"] == pytest.approx(5.0)
    assert budget["closure_error_W"] == pytest.approx(0.0, abs=0.02)
    assert budget["losses_total_W"] == base["cooling"]["heat_budget"]["losses_total_W"]
    assert budget["added_heat_sources"][0]["into"] == "holder_rim_" + side
    # the remark on the high side belongs to heat at a seat only
    assert "added_heat_note" not in rim["cooling"]["bearing_node"]
    assert "added_heat_note" in seat["cooling"]["bearing_node"]


def test_zero_rim_heat_is_no_rim_heat(_real_em_map, monkeypatch):
    volatile = {"solve_time_s", "elapsed_s", "cached"}
    absent = _solve(monkeypatch)
    zero = _solve(monkeypatch, added_heat=_heat("holder_rim_front", 0.0))
    assert ({k: v for k, v in absent.items() if k not in volatile}
            == {k: v for k, v in zero.items() if k not in volatile})


@pytest.mark.parametrize("over", [
    {"rear": _DRY},                                    # no wetted area at that end
    {"cooling_mode": "air", "air_speed_mps": 10.0},    # no jacket
    {"bearing_node": "off"},                           # no holder at all
])
def test_rim_heat_without_a_rim_node_is_refused_by_name(
        over, _real_em_map, monkeypatch):
    with pytest.raises(HTTPException) as error:
        _solve(monkeypatch, added_heat=_heat("holder_rim_rear"), **over)
    assert error.value.status_code == 422
    text = str(error.value.detail)
    assert "named source" in text and "holder rim rear" in text
    assert "coolant_area_mm2" in text


def test_a_dry_rear_holder_does_not_refuse_the_front_rim(_real_em_map, monkeypatch):
    res = _solve(monkeypatch, rear=_DRY, added_heat=_heat("holder_rim_front"))
    assert res["cooling"]["heat_budget"]["closure_error_W"] == pytest.approx(0.0, abs=0.02)


def test_places_key_and_steady_only_rows():
    assert set(ah.by_place([])) == set(ah.PLACES)
    assert ah.active_heat_key(_heat("holder_rim_front", 0.0)) == ()
    keys = {ah.active_heat_key(_heat(p)) for p in ah.PLACES}
    assert len(keys) == len(ah.PLACES)
    assert ah.steady_only_rows(None) == ([], False)
    assert ah.steady_only_rows(_heat("housing") + _heat("holder_rim_rear", 0.0)) == ([], False)
    seat, rim = _heat("bearing_cover_front"), _heat("holder_rim_rear")
    assert ah.steady_only_rows(seat) == (seat, False)
    assert ah.steady_only_rows(seat + rim) == (seat + rim, True)


@pytest.mark.parametrize("into", ["holder_rim_front", "holder_rim_rear"])
def test_the_reduced_networks_refuse_rim_heat_by_name(into):
    from motor_ai_sim.thermal_duty_cycle import DutyCycleError, network_from_steady
    with pytest.raises(DutyCycleError) as error:
        network_from_steady(_hot_housing_map(added_rows=_heat(into)), t_ambient_c=20.0)
    assert error.value.code == "duty_cycle_holder_rim_heat_unsupported"
    assert "named source" in str(error.value) and into in str(error.value)


def test_the_settings_say_that_rim_heat_needs_a_jacket():
    from motor_ai_sim.thermal_settings import cooling_issue
    heat = json.dumps(_heat("holder_rim_front"))
    base = {"ambientT": "40", "boreMode": "none", "addedHeat": heat}
    assert cooling_issue({**base, "coolMode": "manual", "hConv": "1200"}) is None
    issue = cooling_issue({**base, "coolMode": "air", "airSpeed": "10"})
    assert issue and "coolant jacket" in issue
