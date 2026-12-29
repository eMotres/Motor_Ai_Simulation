"""Use a prepared 3-D solver as the loss source of the coupled loop."""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Callable, Mapping

from .coupled_thermal import (CoupledSourceError, deposited_heat, heat_balance,
                              loss_ledger, thermal_projection)

log = logging.getLogger(__name__)


class Prepared3DSource:
    """One mesh, coil model, and warm field for all temperature passes."""

    def __init__(self, session: Any, cancelled: Callable[[], bool],
                 progress: Callable[..., None] | None = None,
                 max_passes: int = 8, limits: Mapping[str, Any] | None = None,
                 masses: Mapping[str, Any] | None = None):
        self.session = session
        self.masses = dict(masses or {})
        self.cancelled = cancelled
        self.progress = progress or (lambda *a, **k: None)
        self.max_passes = max_passes
        self.limits = dict(limits or {})
        self.latest_em: dict[str, Any] = {}
        self.latest_thermal: dict[str, Any] = {}
        self.latest_ledger: dict[str, float] = {}
        self.latest_balance: dict[str, float] = {}
        self.balances: list[dict[str, float]] = []
        self.pass_log: list[dict[str, Any]] = []
        self.pass_count = 0
        self.final_angles = False
        self._cold_retry_used = False

    def check_cancelled(self, body: Mapping[str, Any]) -> None:
        if self.cancelled():
            from motor_ai_sim.routes.coupled import _LoopCancelled
            raise _LoopCancelled()

    def request_final_pass(self) -> None:
        self.final_angles = True

    def solve_em(self, *, body: dict[str, Any], coil_temp_c: float,
                 magnet_temp_c: float | None, inverter: Any = None,
                 controller: Any = None, fresh: bool = False,
                 ledger: bool = False) -> dict[str, Any]:
        """Solve 48 angles at a loop point or 96 at the settled point."""
        self.check_cancelled(body)
        if inverter is not None or controller is not None:
            raise CoupledSourceError("3-D coupled inverter source is unavailable")
        n = 96 if self.final_angles else 48
        self.progress("pass", min(self.pass_count / max(self.max_passes + 1, 1), 0.9),
                      "pass %d: 3-D field at winding %.2f C, magnet %s C" %
                      (self.pass_count + 1, coil_temp_c,
                       "unset" if magnet_temp_c is None else "%.2f" % magnet_temp_c),
                      pass_number=self.pass_count + 1, passes=self.max_passes + 1,
                      temperatures_C={"winding": coil_temp_c,
                                      "magnet": magnet_temp_c})
        def attempt(cold: bool = False) -> Mapping[str, Any]:
            self.check_cancelled(body)
            started = time.perf_counter()
            self.pass_count += 1
            row = {"pass": self.pass_count, "angles": n,
                   "coil_input_c": coil_temp_c,
                   "magnet_input_c": magnet_temp_c,
                   "current_A_rms": body.get("I_phase_rms"),
                   "cold_retry": cold}
            self.pass_log.append(row)
            try:
                result = self.session.solve_pass(
                    body=body, coil_temp_c=coil_temp_c,
                    magnet_temp_c=magnet_temp_c, n_angles=n)
            except BaseException:
                row["status"] = "error"
                row["em_elapsed_s"] = time.perf_counter() - started
                raise
            row["em_elapsed_s"] = time.perf_counter() - started
            self.check_cancelled(body)
            if not isinstance(result, Mapping) or not isinstance(result.get("summary"), Mapping):
                row["status"] = "missing_summary"
                raise CoupledSourceError("prepared 3-D pass has no EM summary")
            summary = result["summary"]
            row.update(status=("converged" if summary.get("nonlinear_converged") is True
                               else "nonlinear_unverified"),
                       worst_misfit=summary.get("worst_misfit"),
                       newton_steps=summary.get("newton_steps"))
            return result

        result = attempt()
        if result["summary"].get("nonlinear_converged") is not True:
            from motor_ai_sim.routes import coupled as cp
            budget = cp._SOURCE_CONT_EM_BUDGET.get()
            operation = getattr(getattr(self.session, "machine", None), "w", None)
            release = getattr(operation, "release", None)
            if budget is not None and not self._cold_retry_used and callable(release):
                self.check_cancelled(body)
                self._cold_retry_used = True
                cp._source_count_em_attempt(body, coil_temp_c, magnet_temp_c)
                self.check_cancelled(body)
                release()
                self.check_cancelled(body)
                result = attempt(cold=True)
            if result["summary"].get("nonlinear_converged") is not True:
                log.warning("prepared 3-D pass unverified after %d attempt(s): %s",
                            2 if self.pass_log[-1]["cold_retry"] else 1,
                            self.pass_log[-1])
                raise CoupledSourceError("prepared 3-D pass did not converge its nonlinear field")
        losses = loss_ledger(result.get("losses_W"))
        projection = thermal_projection(result.get("thermal_projection"), losses)
        em = dict(result)
        em["summary"] = {**result["summary"], **self.masses}
        em["thermal_projection"] = projection
        em["losses_W"] = losses
        em["n_angles"] = n
        self.latest_em, self.latest_ledger = em, losses
        return em

    def solve_thermal(self, *, body: dict[str, Any], cooling: dict[str, Any],
                      coil_temp_c: float, magnet_temp_c: float | None,
                      rpm: float, bearing_temp_c: float | None,
                      em: dict[str, Any]) -> dict[str, Any]:
        """Give the 3-D pass's conservative projection to the existing model."""
        self.check_cancelled(body)
        if not em:
            em = self.latest_em
        if em is not self.latest_em and not em.get("rating_scaled_from_3d"):
            raise CoupledSourceError("thermal solve received a stale 3-D pass")
        from motor_ai_sim.thermal_added_heat import normalize_added_heat
        projected = em["thermal_projection"]
        rows = list(projected.get("added_heat_rows") or [])
        normalized = normalize_added_heat(rows)
        for kind in ("bolts", "covers"):
            watts = sum(float(row["W"]) for raw, row in zip(rows, normalized)
                        if raw.get("kind") == kind)
            if abs(watts - em["losses_W"][kind]) > max(1e-8, em["losses_W"][kind] * 1e-6):
                raise CoupledSourceError("%s heat lacks an exact added-heat destination" % kind)
        if any(raw.get("kind") not in ("bolts", "covers") for raw in rows):
            raise CoupledSourceError("3-D added heat has an unknown source kind")
        cooling = dict(cooling)
        old_rows = normalize_added_heat(cooling.get("added_heat"))
        names = {row["name"] for row in old_rows}
        if any(row["name"] in names for row in normalized):
            raise CoupledSourceError("3-D added heat duplicates a cooling source")
        cooling["added_heat"] = old_rows + normalized
        external_added_heat = sum(float(row["W"]) for row in old_rows)
        from motor_ai_sim.routes import coupled as cp
        from motor_ai_sim.routes import thermal as th

        kw = dict(cooling)
        kw.update(rpm=float(rpm), gamma_deg=cp._f(body, "gamma_deg", 0.0),
                  I_phase_rms=cp._f(body, "I_phase_rms", 0.0),
                  n_steps_per_period=int(body.get("n_steps_per_period") or cp._EDDY_STEPS),
                  n_periods=cp._f(body, "n_periods", 1.0),
                  **cp._mesh_kw(body, ("mesh_size_mm", "min_size_mm",
                                       "outer_air_factor", "n_sectors")),
                  component_mesh=str(body.get("component_mesh") or ""),
                  geo=body.get("geo"), coil_temp_c=float(coil_temp_c),
                  magnet_temp_c=magnet_temp_c, op_mode=body.get("mode"),
                  six_phase_open_set=cp._six_open_of(body),
                  _em_map=em["thermal_projection"],
                  _em_loss_source={"kind": "field3d_coupled",
                                   "note": "prepared 3-D whole-machine loss projection"})
        if bearing_temp_c is not None:
            kw["bearing_temp_c"] = float(bearing_temp_c)
        if body.get("rpm") not in (None, ""):
            kw["loss_map_rpm"] = float(rpm)
        measured: dict[str, Any] = {}
        kw["_heat_balance_capture"] = measured
        started = time.perf_counter()
        result = th.solve_thermal_field(**kw)
        self.check_cancelled(body)
        ledger = dict(em["losses_W"])
        mechanical = {
            "bearing": measured["bearing_generated_W"],
            "air": measured["windage_gap_generated_W"] + measured["windage_faces_generated_W"],
        }
        for key, actual in mechanical.items():
            if key in ledger and abs(ledger[key] - actual) > max(1e-8, actual * 1e-6):
                raise CoupledSourceError("3-D %s loss differs from shared mechanical model" % key)
            ledger[key] = actual
        if external_added_heat:
            ledger["external_added_heat"] = external_added_heat
        apart = {"bearing": measured["bearing_unmodelled_W"], "air": measured["windage_unmodelled_W"]}
        taken = {**ledger, **{key: ledger[key] - watts for key, watts in apart.items()}}  # the rest warms the air around, not the motor
        deposition = deposited_heat(taken, measured)
        balance = heat_balance(taken, measured)
        balance["deposited_by_node_W"] = deposition
        balance["heat_not_in_the_thermal_model_W"] = apart
        ledger = taken
        result["field3d_heat_balance"] = balance
        self.balances.append(balance)
        if em is self.latest_em:
            self.latest_thermal, self.latest_balance = result, balance
            self.latest_ledger = ledger
            row = self.pass_log[-1]
            if "thermal_elapsed_s" in row:
                row = {"kind": "rating_reference", "pass": self.pass_count}
                self.pass_log.append(row)
            row["thermal_elapsed_s"] = time.perf_counter() - started
            row["balance"] = balance
        else:
            self.pass_log.append({"kind": "rating_trial",
                                  "thermal_elapsed_s": time.perf_counter() - started,
                                  "balance": balance})
        components = result.get("components") or {}
        self.progress("thermal", min(self.pass_count / max(self.max_passes + 1, 1), 0.9),
                      "pass %d: temperatures" % self.pass_count,
                      pass_number=self.pass_count, passes=self.max_passes + 1,
                      temperatures_C={name: row.get("avg") for name, row in
                                      components.items() if isinstance(row, Mapping)})
        return result

    def scale_reference_map(self, reference_em: Mapping[str, Any],
                            factor: float) -> dict[str, Any]:
        """Use the shared continuous rating's copper map scaling."""
        from motor_ai_sim.routes.coupled import _cr_scaled_map

        if not math.isfinite(float(factor)) or float(factor) < 0:
            raise CoupledSourceError("rating copper factor is invalid")
        if "thermal_projection" in reference_em:
            reference = reference_em
        elif reference_em is self.latest_em.get("thermal_projection"):
            reference = self.latest_em
        else:
            raise CoupledSourceError("rating reference is not this 3-D pass")
        projected = _cr_scaled_map(reference["thermal_projection"], factor)
        nodes = dict(projected["represented_loss_nodes_W"])
        losses = dict(reference["losses_W"])
        for key in ("copper_dc_slot", "copper_ac_slot", "copper_dc_end", "copper_ac_end"):
            nodes[key] = losses[key] * factor
            losses[key] = nodes[key]
        projected["represented_loss_nodes_W"] = nodes
        scaled = dict(reference)
        scaled.update(thermal_projection=projected, losses_W=losses,
                      rating_scaled_from_3d=True)
        return scaled


def _masses(geometry: Mapping[str, Any]) -> dict[str, Any]:
    """The masses of the parts, which the continuous rating takes from the summary of a pass."""
    from motor_ai_sim.config import get_config
    from motor_ai_sim.routes.simulation import _compute_masses
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override, params_from_config
    got = _compute_masses(params_from_config(geo_override=dict(geometry)),
                          merge_geo_override(dict(get_config().get("geometry") or {}), dict(geometry)))
    return {"mass_components": got["components"], "part_states": got.get("part_states") or {}}


def _prepare(spec: Mapping[str, Any], progress: Callable[..., None],
             cancelled: Callable[[], bool]) -> Any:
    """Require the protected 3-D solver's reusable coupled capability."""
    from motor_ai_sim.simulation.static3d import engine
    prepare = getattr(engine, "prepare_coupled", None)
    if not callable(prepare):
        raise CoupledSourceError("3-D solver has no prepare_coupled capability")
    session = prepare(spec, progress=progress, cancelled=cancelled)
    try:
        if not callable(getattr(session, "solve_pass", None)) or not callable(getattr(session, "write_final", None)):
            raise CoupledSourceError("prepared 3-D solver lacks solve_pass or write_final")
        state = getattr(session, "retained_state", None)
        if not isinstance(state, Mapping) or "peak_bytes" not in state:
            raise CoupledSourceError("prepared 3-D solver lacks retained memory accounting")
        peak_value = float(state["peak_bytes"])
        if not (math.isfinite(peak_value) and 0 < peak_value <= 20_000_000_000):
            raise CoupledSourceError("prepared 3-D solver exceeds 20 GB memory budget")
        buffers = state.get("buffers")
        if not isinstance(buffers, Mapping) or not buffers:
            raise CoupledSourceError("prepared 3-D solver lacks retained buffer accounting")
        used = 0
        for name, value in buffers.items():
            if not isinstance(name, str) or not isinstance(value, int) or value < 0:
                raise CoupledSourceError("prepared 3-D retained buffer size is invalid")
            used += value
        if used > peak_value:
            raise CoupledSourceError("prepared 3-D retained buffers exceed peak memory")
        if state.get("peak_kind") not in ("bounded", "measured"):
            raise CoupledSourceError("prepared 3-D memory bound has no provenance")
    except BaseException:
        close = getattr(session, "close", None)
        if callable(close):
            close()
        raise
    return session


def solve(spec: Mapping[str, Any], out: Any,
          progress: Callable[..., None], cancelled: Callable[[], bool]) -> None:
    """Solve a 3-D point through the established coupled route and write it last."""
    import json
    from motor_ai_sim.coupled_loss_source import run_with_source
    from .run_format import write_json

    settings = dict((spec.get("settings") or {}).get("coupled") or {})
    if not isinstance(settings.get("thermal_settings"), dict):
        raise CoupledSourceError("3-D coupled request lacks frozen thermal settings")
    mode = str(settings.get("solve_to") or "steady")
    if mode not in ("steady", "continuous"):
        raise CoupledSourceError("coupled.solve_to must be steady or continuous")
    body = dict(spec.get("inputs") or {})
    body["I_phase_rms"] = float(body.pop("current_A_rms"))
    body["n_steps_per_period"] = 48
    body["geo"] = json.dumps(spec["geometry"])
    body.update(drive="current", hold_torque=False, mechanical=False,
                cold_constants=False, sine_compare=False)
    limits = settings.get("limits")
    required_limits = {"winding_continuous_c", "winding_peak_c", "magnet_c", "application"}
    if (not isinstance(limits, Mapping) or not required_limits <= set(limits)
            or set(limits) - required_limits - {"origin"}):
        raise CoupledSourceError("3-D coupled request lacks frozen thermal limits")
    body["coupled_limits"] = dict(limits)
    if limits["magnet_c"] is not None:
        body["magnet_limit_c"] = float(limits["magnet_c"])
    body.update({k: settings[k] for k in ("tol_k", "damping") if k in settings})
    body["thermal_settings"] = dict(settings["thermal_settings"])
    body["max_iter"] = int(settings.get("max_passes", 8))
    body["solve_to"] = mode
    body["run_id"] = str((spec.get("head") or {}).get("run_id") or "")
    progress("mesh", 0.0, "preparing coupled 3-D field")
    session = _prepare(spec, progress, cancelled)
    source = Prepared3DSource(session, cancelled, progress,
                              max_passes=body["max_iter"], limits=limits,
                              masses=_masses(spec["geometry"]) if mode == "continuous" else None)
    try:
        coupled = run_with_source(source, body)
        if cancelled():
            raise CoupledSourceError("3-D coupled run stopped")
        if not source.final_angles or source.latest_em.get("n_angles") != 96:
            raise CoupledSourceError("settled point lacks its 96-angle final pass")
        if not source.latest_thermal or not source.latest_balance:
            raise CoupledSourceError("settled point lacks a balanced thermal map")
        verdict = coupled.get("coupling") or {}
        if not verdict.get("converged") and verdict.get("mode") != "limited":
            raise CoupledSourceError("3-D coupled point did not converge")
        progress("write", 0.95, "3-D field and temperatures")
        session.write_final(out, source.latest_em)
        thermal = {"coupling": verdict, "field": source.latest_thermal,
                   "solve_to": mode,
                   "em_summary": dict(source.latest_em.get("summary") or {}),
                   "temperatures_C": {
                       name: component.get("avg") for name, component in
                       (source.latest_thermal.get("components") or {}).items()
                       if isinstance(component, Mapping)
                       and isinstance(component.get("avg"), (int, float))},
                   "losses_W": source.latest_ledger,
                   "heat_balance": source.latest_balance,
                   "passes": source.pass_count,
                   "pass_log": source.pass_log,
                   "balances": source.balances,
                   "retained_state": dict(session.retained_state)}
        if mode == "continuous":
            thermal["continuous_rating"] = verdict.get("continuous_rating")
        write_json(out.folder / "thermal.json", thermal)
        out.doc["thermal"] = {"file": "thermal.json", "passes": source.pass_count,
                              "heat_balance": source.latest_balance}
    finally:
        close = getattr(session, "close", None)
        if callable(close):
            close()
