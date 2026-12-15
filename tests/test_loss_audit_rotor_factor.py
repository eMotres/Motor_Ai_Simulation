"""F5 rotor-iron thermal-map scaling regressions; no FEM."""
import ast
from pathlib import Path

import pytest

from motor_ai_sim import coupled_pwm_final as pf
from motor_ai_sim.simulation.sb_domains import DOM_ROTOR, DOM_STATOR


def _summary(raw, *, closed=False, detrended=None):
    return {
        "P_core_rotor_W": raw,
        "P_core_W": 40.0,
        "P_loss_total_W": 50.0,
        "P_loss_rotor_W": 20.0,
        "P_elec_in_W": 100.0,
        "op_mode": "generator",
        "efficiency": 0.8,
        "P_core_terms": {"rotor": {
            "window_closed": closed,
            "surface_raw_window_candidate_W": raw,
            "surface_detrended_candidate_W": detrended,
        }},
    }


def _map():
    # The rotor density integrates to 10 W; stator iron contributes 30 W.
    return {
        "domain_per_tri": [DOM_ROTOR, DOM_ROTOR, DOM_STATOR],
        "loss_density_per_tri": [4.0, 6.0, 30.0],
        "triangle_area_m2": [1.0, 1.0, 1.0],
        "P_fe_W": 40.0,
        "P_fe_exact_W": 40.0,
        "P_loss_total_W": 50.0,
        "P_loss_total_exact_W": 50.0,
    }


@pytest.mark.parametrize("factor, closed, detrended", [
    (0.0, False, 0.0),
    (1.0, True, None),
    (0.4, False, 4.0),
])
def test_selection_summary_map_and_integrated_density_agree(factor, closed, detrended):
    pwm = _summary(10.0, closed=closed, detrended=detrended)
    sine = _summary(factor * 10.0, closed=True)
    selection = pf.rotor_iron_selection(pwm, sine)
    assert selection["factor"] == pytest.approx(factor)
    assert selection["selected_W"] == pytest.approx(10.0 * factor)

    summary = pf.apply_to_summary(pwm, selection)
    scaled = pf.scale_map_rotor_iron(_map(), selection, rotor_tag=DOM_ROTOR)
    areas = scaled["triangle_area_m2"]
    density = scaled["loss_density_per_tri"]
    rotor_integral = sum(a * q for a, q, tag in zip(
        areas, density, scaled["domain_per_tri"]) if tag == DOM_ROTOR)
    assert rotor_integral == pytest.approx(summary["P_core_rotor_W"], abs=1e-9)
    assert sum(a*q for a,q,tag in zip(areas,density,scaled["domain_per_tri"])
               if tag == DOM_STATOR) == pytest.approx(30.0)
    assert scaled["P_fe_exact_W"] == pytest.approx(30.0 + 10.0 * factor)
    assert scaled["P_loss_total_exact_W"] == pytest.approx(40.0 + 10.0 * factor)
    assert summary["P_core_W"] == pytest.approx(30.0 + 10.0 * factor)
    assert summary["P_loss_total_W"] == pytest.approx(40.0 + 10.0 * factor)
    assert summary["P_loss_rotor_W"] == pytest.approx(10.0 + 10.0 * factor)

    if factor == 0.0:
        assert rotor_integral == 0.0
        assert scaled["P_loss_total_exact_W"] == 40.0
    if factor == 1.0:
        assert density == [4.0, 6.0, 30.0]
        assert scaled["P_loss_total_exact_W"] == 50.0
        assert "rotor_iron_selection" not in scaled
    if factor == 0.4:
        assert density == pytest.approx([1.6, 2.4, 30.0])


def test_production_caller_passes_zero_factor_unconditionally():
    route = Path(__file__).resolve().parent.parent / "src/motor_ai_sim/routes/coupled.py"
    source = route.read_text(encoding="utf-8-sig")
    start = source.index('_sel = _pwmf.rotor_iron_selection(em_k.get(\"summary\") or {}, s0)')
    end = source.index("except HTTPException as exc:", start)
    caller = source[start:end]
    call_at = caller.index("_pwmf.scale_map_rotor_iron(_map, _sel,")
    guard_at = caller.index('if (_sel.get("factor") is not None')
    assert call_at < guard_at
    assert 'float(_sel["factor"]) != 1.0' in caller
    assert '(_sel.get("factor") or 1.0)' not in caller
    assert 'if _map.get("rotor_iron_selection") is not None:' in caller
    assert '_src = dict(_src, rotor_iron=_map["rotor_iron_selection"])' in caller
    assert 'PWM pass %d - %s' in caller
    # Parse the production module too, to catch accidental source damage.
    ast.parse(source)
