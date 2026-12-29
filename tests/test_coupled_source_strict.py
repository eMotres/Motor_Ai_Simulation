"""Stub checks for strict 3-D S1 thermal fixed points."""
import pytest


def _verify(monkeypatch, *, slope=0.0, target=90.0, tol=1.0,
            winding=80.0, magnet_mode="affine", bearing_mode="normal",
            max_passes=6):
    from motor_ai_sim.coupled_loss_source import installed
    from motor_ai_sim.routes import coupled as cp

    calls = []

    def em(body, *, coil_temp_c, magnet_temp_c, **kw):
        calls.append((float(body["I_phase_rms"]), float(coil_temp_c),
                      float(magnet_temp_c)))
        return {"summary": {"I_phase_rms_A": float(body["I_phase_rms"]),
                            "T_em_avg_Nm": 1.0, "P_loss_total_W": 100.0}}

    def thermal(body, cooling, *, coil_temp_c, magnet_temp_c,
                bearing_temp_c, **kw):
        if magnet_mode == "missing":
            magnet = None
        elif magnet_mode == "nonfinite":
            magnet = float("nan")
        elif magnet_mode == "drift":
            magnet = float(magnet_temp_c) + slope
        else:
            magnet = target + slope * (float(magnet_temp_c) - target)
        seat = (None if bearing_mode == "missing" else
                float(bearing_temp_c) if bearing_temp_c is not None else 80.0)
        field = {"components": {
            "winding": {"avg": winding, "max": winding},
            "magnet": {"avg": magnet, "max": magnet}}}
        if seat is not None:
            field["cooling"] = {"bearing_node": {
                "mode": "solved", "t_bearing_max_c": seat}}
        return field

    monkeypatch.setattr(cp, "_em_run", em)
    monkeypatch.setattr(cp, "_thermal_solve", thermal)
    body = {"I_phase_rms": 10.0, "tol_k": tol}
    with installed(object()):
        result = cp._s1_verify(
            body, cooling={"ambient_temp": 25.0}, rpm=1000.0,
            inverter=None, i_estimate=10.0, coil_temp_c_guess=80.0,
            magnet_temp_c_guess=70.0 if magnet_mode == "affine" else 50.0,
            limiting_part="winding", limit_c=81.0, max_passes=max_passes,
            winding_mean=True, bearing_temp_c=80.0,
            limits={"winding": 81.0})
    return result, calls


@pytest.mark.parametrize("slope", [0.02, 0.3])
def test_same_current_slope_settles_without_extra_em_search(monkeypatch, slope):
    result, calls = _verify(monkeypatch, slope=slope)
    assert result["verified"] is True
    assert len(calls) <= 3
    assert {row[0] for row in calls} == {10.0}
    assert result["residual_K"]["magnet"] < 1.0


def test_limit_held_magnet_drift_never_verifies_at_cap(monkeypatch):
    result, calls = _verify(monkeypatch, slope=1.2, magnet_mode="drift",
                            max_passes=2)
    assert result["verified"] is False
    assert result["settled"] is False
    assert {row[0] for row in calls} == {10.0}
    assert "residual" in result["note"]


def test_source_uses_raw_one_kelvin_band_not_legacy_two(monkeypatch):
    result, calls = _verify(monkeypatch, slope=1.0, magnet_mode="drift",
                            max_passes=1)
    assert result["verified"] is False
    assert result["residual_K"]["magnet"] == 1.0
    assert result["body_band_K"] == 1.0


def test_missing_magnet_mean_cannot_verify(monkeypatch):
    result, calls = _verify(monkeypatch, magnet_mode="missing", max_passes=1)
    assert result["verified"] is False
    assert "magnet" in result["missing_settle_readings"]


def test_nonfinite_magnet_map_stops_before_another_em(monkeypatch):
    result, calls = _verify(monkeypatch, magnet_mode="nonfinite", max_passes=3)
    assert result["verified"] is False
    assert len(calls) == 1
    assert "magnet" in result["missing_settle_readings"]


def test_missing_bearing_output_cannot_verify(monkeypatch):
    result, calls = _verify(monkeypatch, bearing_mode="missing", max_passes=1)
    assert result["verified"] is False
    assert "bearing" in result["missing_settle_readings"]


def test_tiny_limit_overage_is_not_rounded_away(monkeypatch):
    result, calls = _verify(monkeypatch, winding=81.0004, max_passes=1)
    assert result["verified"] is False
    assert result["miss_K"] > 0.0
