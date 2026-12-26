"""Where the d axis of the motor lies, by the 2-D solver's own rule.

The 2-D run measures it once per motor (a no-load solve over one period) and keeps it in its cache; a 3-D run of a motor nobody has measured yet does the same
as its first step, with the same function, so both sides turn the current from the same axis.  The angle is never guessed."""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

log = logging.getLogger(__name__)

#: what measuring it takes until a run of this workspace says it better (``store.axis_seconds``): 41, 36 and 58 s inside the runs of three public motors of 30, 100
#: and 200 mm with 12 and 24 slots, 2 threads of a busy server (job s3x-189, 26 Dec 2026)
SECONDS = 40


def _machine(override: Optional[Mapping[str, Any]], connection: Optional[str]) -> Tuple[Any, Dict[str, Any], Dict[str, Any]]:
    """Parameters, geometry and winding exactly as a 2-D run of this motor makes them: they are the name of its place in the cache."""
    from motor_ai_sim.config import get_config
    from motor_ai_sim.simulation.fem_solver_2d import _params_from_geo_dict
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override, params_from_config
    from motor_ai_sim.winding import parse_connection
    cfg = get_config() or {}
    geo = merge_geo_override(dict(cfg.get("geometry") or {}), dict(override) if override else None)
    wind = dict(cfg.get("winding") or {})
    if connection:
        paths, series = parse_connection(str(connection))
        wind.update(connection=str(connection), n_series=series, n_parallel=paths)
    return (_params_from_geo_dict(geo) if override else params_from_config()), geo, wind


def known(override: Optional[Mapping[str, Any]], connection: Optional[str]) -> Optional[float]:
    """The angle the 2-D side already has for this motor, or ``None``; nothing is solved."""
    from motor_ai_sim.simulation import fem_solver_2d as F
    try:
        key = F._daxis_topology_key(*_machine(override, connection))
        return float(F._DAXIS_CACHE[key]) if key in F._DAXIS_CACHE else F._daxis_disk_entry(F._daxis_disk_path(), "_".join(str(x) for x in key))
    except Exception as e:                                   # noqa: BLE001 - not known is a full answer here: the run measures it
        log.info("d axis of this motor is not known yet: %s", e)
        return None


def in_these_slots(angle: float, override: Optional[Mapping[str, Any]], connection: Optional[str]) -> Tuple[float, Optional[float]]:
    """``(angle, None)``: a typed or stored angle in today's numbers of the slots, by the rule of the 2-D solver (``geometry_2d.daxis_in_these_slots``: one from
    before 26 Dec 2026 is turned, once).  ``(angle, the motor's own)``: it is the d axis of another machine, which the 2-D solver refuses."""
    from motor_ai_sim.simulation.geometry_2d import build_winding_layout, daxis_in_these_slots, foreign_daxis
    p, _geo, wind = _machine(override, connection)
    layout = build_winding_layout(p.num_slots, p.num_poles // 2, single_layer=int(wind.get("layers") or 1) == 1, layout_str=wind.get("layout") or None)
    here, _turned = daxis_in_these_slots(float(angle), p.num_slots, p.num_poles, layout)
    return here, foreign_daxis(here, p.num_slots, p.num_poles, layout)


def measure(override: Optional[Mapping[str, Any]], connection: Optional[str], progress: Callable[..., None]) -> float:
    """Solves the no-load period of the 2-D side when nobody has yet; raises when that solve does not converge."""
    from motor_ai_sim.simulation import fem_solver_2d as F
    p, geo, wind = _machine(override, connection)

    def seen(done: Any, total: Any, phase: Any = None) -> None:
        if done is not None and total:
            progress("daxis", 0.05 * float(done) / float(total), "%d / %d" % (int(done), int(total)))

    return float(F._resolve_daxis_shift(p, geo, wind, int(p.num_poles) // 2, dict(override) if override else None, -1, progress_cb=seen))
