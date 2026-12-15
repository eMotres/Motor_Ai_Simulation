"""Torque-side-aware diagnostics for the raw transient field balance."""
from __future__ import annotations

from typing import Any, Dict, Optional

from motor_ai_sim.shaft_convention import balance_of, drag


def field_energy_diagnostic(*, torque_nm: float, rpm: float,
                            torque_method: Optional[str],
                            eddy_coupled: bool, rotor_eddy_solved: bool,
                            p_fe_w: float, p_mag_w: float, p_shaft_w: float,
                            p_sleeve_w: float, p_cu_ac_solved_w: float,
                            p_loss_w: float, p_elec_raw_w: float,
                            p_winding_r_w: float) -> Dict[str, Any]:
    """Return selected-torque mechanical and independent raw-field diagnostics.

    Shaft power uses the common convention at k=None. The field residual is
    kept independent of that reconstructed balance: raw terminal power minus
    winding resistance is compared with signed rotor work and only the eddy
    losses actually solved in the field.
    """
    dr = drag(torque_method=torque_method, eddy_coupled=eddy_coupled,
              rotor_eddy_coupled=rotor_eddy_solved, p_fe=p_fe_w,
              p_mag=p_mag_w, p_shaft=p_shaft_w, p_sleeve=p_sleeve_w,
              p_cu_ac_solved=p_cu_ac_solved_w)
    b = balance_of(dr, t_field_nm=torque_nm, rpm=rpm, k=None,
                   p_loss_w=p_loss_w)
    sign = -1.0 if b["op_mode"] == "generator" else 1.0
    p_mech_signed = sign * float(b["P_mech_W"])
    p_airgap_signed = float(torque_nm) * float(b["omega"])
    p_cu_field = (float(p_cu_ac_solved_w) if eddy_coupled else 0.0)
    p_rotor_field = (float(p_mag_w) + float(p_shaft_w) + float(p_sleeve_w)
                     if eddy_coupled and rotor_eddy_solved else 0.0)
    p_field_in = float(p_elec_raw_w) - float(p_winding_r_w)
    solved_loss = p_cu_field + p_rotor_field
    p_rotor_work = (p_airgap_signed if dr["side"] == "rotor"
                    else p_airgap_signed - p_cu_field - p_rotor_field)
    residual = p_field_in - p_rotor_work - solved_loss
    return {
        "P_mech_balance_W": p_mech_signed,
        "P_airgap_W": p_airgap_signed,
        "P_field_in_W": p_field_in,
        "P_field_solved_loss_W": solved_loss,
        "P_rotor_work_W": p_rotor_work,
        "residual_W": residual,
        "residual_rel": residual / abs(float(p_elec_raw_w)) if p_elec_raw_w else None,
        "torque_method": torque_method,
        "torque_side": dr["side"],
        "boundary": "rotor_mechanical_work",
    }
