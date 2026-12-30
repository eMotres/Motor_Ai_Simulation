"""Pure checks of the common best-angle voltage boundary."""

import math

import pytest

from motor_ai_sim import best_angle as BA


def test_linear_machine_speed_boundary():
    angle = lambda current: 0.0
    voltage = lambda current, gamma, rpm: math.hypot(0.1 * current, 0.02 * rpm)
    limit = 10.0
    speed = BA.max_speed(angle, voltage, limit, 40.0, rpm_max=1000.0)
    assert speed == pytest.approx(math.sqrt(limit**2 - 4.0**2) / 0.02, rel=1e-10)
    assert BA.operating_angle(angle, voltage, limit, 40.0, speed)[1] == "best_angle"
    assert BA.operating_angle(angle, voltage, limit, 40.0, speed * 1.01) == (None, "voltage")
    assert BA.max_current(angle, voltage, limit, 100.0, 200.0) == pytest.approx(
        math.sqrt(limit**2 - 2.0**2) / 0.1, rel=1e-10)


def test_reluctance_angle_is_kept_without_extra_negative_d_current():
    angle = lambda current: 24.0 if current else 0.0
    voltage = lambda current, gamma, rpm: 0.03 * rpm + current / 10.0 - gamma / 100.0
    assert BA.operating_angle(angle, voltage, 8.0, 30.0, 100.0) == (24.0, "best_angle")
    assert BA.operating_angle(angle, voltage, 8.0, 30.0, 200.0) == (None, "voltage")


def test_largest_current_can_follow_an_infeasible_lower_interval():
    angle = lambda current: 0.0
    voltage = lambda current, gamma, rpm: 12.0 if 2.0 < current < 4.0 else current
    assert BA.max_current(angle, voltage, 10.0, 0.0, 12.0) == pytest.approx(10.0)
