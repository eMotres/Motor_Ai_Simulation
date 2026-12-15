"""Pure regressions for loss-audit fixes; no solver or catalogue data."""
import numpy as np
import pytest
import hashlib
import json


@pytest.mark.parametrize("conservative_factor", [1.0, 1.2])
def test_copper_heat_integrates_over_final_cut_mesh_volume(conservative_factor):
    """Rounded/cut coil geometry still receives the full conservative Pcu."""
    from motor_ai_sim.routes.thermal import _thermal_source_density

    # The full-machine nominal copper area is 1e-5 m². This sector retains
    # only 75% of its nominal quarter-sector area after clipping/rounding.
    nominal_full_area_m2 = 1e-5
    stack_length_m = 0.03
    symmetry = 4.0
    retained_area_m2 = 0.75 * nominal_full_area_m2 / symmetry
    verts = np.array([[0.0, 0.0], [2.0 * retained_area_m2, 0.0], [0.0, 1.0]])
    tris = np.array([[0, 1, 2]], dtype=int)
    coil_mask = np.array([True])
    p_cu_w = 100.0
    p_cu_heat_w = p_cu_w * conservative_factor

    q = _thermal_source_density(verts, tris, coil_mask, p_cu_heat_w,
                                stack_length_m, symmetry)
    actual_integral_w = q * retained_area_m2 * stack_length_m * symmetry
    old_nominal_integral_w = (
        p_cu_heat_w / (nominal_full_area_m2 * stack_length_m)
        * retained_area_m2 * stack_length_m * symmetry)

    assert old_nominal_integral_w == pytest.approx(p_cu_heat_w * 0.75)
    assert actual_integral_w == pytest.approx(p_cu_heat_w, rel=0.001)
    with pytest.raises(ValueError, match="no final mesh elements"):
        _thermal_source_density(verts, tris, np.array([False]), p_cu_heat_w,
                                stack_length_m, symmetry, strict=True)


def test_loss_balance_basis_ages_old_build_signatures_even_with_count_alias():
    from motor_ai_sim.routes import family as fam

    die = {"geometry": {"num_slots": 12, "num_poles": 14}}
    cfg = {"materials": {}, "winding": {"connection": "Y"}}
    old_source = {"geo": die["geometry"], "ov": {}, "winding": cfg["winding"],
                  "materials": {}}
    old_signature = hashlib.sha1(
        json.dumps(old_source, sort_keys=True, default=str).encode()).hexdigest()[:12]
    cfg["build_sig_count_aliases"] = {old_signature: ["old-count-alias"]}

    current_signatures = fam._build_sigs(die, cfg)
    assert fam.build_sig_moved(old_signature, current_signatures)
    assert fam.build_sig_moved("old-count-alias", current_signatures)
