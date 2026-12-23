"""The drive check of a continuous point reads the winding the way the rating did.

A RATED winding is judged on the coils' mean (``winding_basis = "mean"``).  The
check under the controller's PWM losses used to read the hottest conductor
against that same limit: a point that sits exactly on its limit was reported
"over" by the hot spot's own offset, and its current cut for it.
"""
from __future__ import annotations

import math

import pytest

from motor_ai_sim.routes.coupled import _pwm_rating_check

AIR = {"ambient_temp": 20.0}


def _rating(part="winding", basis="mean", limit=180.0):
    return {"limiting_part": part, "winding_basis": basis,
            "limits_c": {part: limit}, "I_cont_A_rms": 100.0}


def _field(mean, hottest, magnet=90.0):
    return {"components": {"winding": {"avg": mean, "max": hottest},
                           "magnet": {"avg": magnet - 1.0, "max": magnet}}}


def test_a_rated_point_on_its_limit_is_not_over_it():
    got = _pwm_rating_check(_rating(), _field(179.5, 185.0), AIR)
    assert got["actual_c"] == 179.5 and got["margin_K"] == pytest.approx(0.5)
    assert "I_cont_pwm_estimate_A" not in got and "note" not in got


def test_a_rated_point_that_runs_hot_is_corrected_from_its_mean():
    got = _pwm_rating_check(_rating(), _field(184.0, 191.0), AIR)
    assert got["margin_K"] == pytest.approx(-4.0)
    assert got["I_cont_pwm_estimate_A"] == pytest.approx(
        100.0 * math.sqrt(160.0 / 164.0), abs=1e-3)
    assert "184.0" in got["note"]


def test_a_point_judged_on_the_hot_spot_still_is():
    got = _pwm_rating_check(_rating(basis="max"), _field(179.5, 185.0), AIR)
    assert got["actual_c"] == 185.0 and got["margin_K"] == pytest.approx(-5.0)


def test_the_magnet_and_the_bodies_are_read_where_they_are():
    got = _pwm_rating_check(_rating("magnet", limit=120.0),
                            _field(150.0, 155.0, magnet=118.0), AIR)
    assert got["actual_c"] == 118.0 and got["margin_K"] == pytest.approx(2.0)
    fld = _field(100.0, 104.0)
    fld["cooling"] = {"heat_path": {"body": "housing", "t_body_c": 61.0}}
    got = _pwm_rating_check(_rating("housing", limit=60.0), fld, AIR)
    assert got["actual_c"] == 61.0 and got["margin_K"] == pytest.approx(-1.0)


def test_a_map_without_the_part_says_nothing():
    got = _pwm_rating_check(_rating("winding"), {}, None)
    assert got["actual_c"] is None and got["margin_K"] is None
