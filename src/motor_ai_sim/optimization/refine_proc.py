"""Isolated FEM-transient evaluation of ONE candidate design.

Run as a subprocess (``python -m motor_ai_sim.optimization.refine_proc``) reading
a JSON spec on stdin and writing a JSON result on stdout.  Running each FEM
transient in its own process isolates the occasional LLVM/JIT crash in the FEM
stack from the API server — a crashed eval just yields a failed design, not a
dead backend.  It also evaluates the candidate via geo_override, so the global
config / Simulation state is never touched.
"""
from __future__ import annotations

import logging
import math
import os
from typing import Dict, Any, Literal, Optional

log = logging.getLogger(__name__)

_KERNEL = None


def _excitation_args(sim: Dict[str, Any], say: bool = True) -> Dict[str, Any]:
    """The EXCITATION SOURCE a candidate is evaluated on, from the shared config
    (``say`` False: without the log line about a source that is replaced).

    Each source's extra parameters travel ONLY with that source: the transient
    route refuses a ``v_bus`` that arrives with a current drive rather than
    ignore it (a parameter quietly dropped is how a run answers a different
    question than the one on screen), so sending them unconditionally would 422
    every ordinary candidate.

    ``custom_current`` cannot be reproduced here at all — its waveform is up to
    20 000 samples and deliberately does NOT live in the shared config, which
    every off-tab consumer reads — so the candidate falls back to the sinusoidal
    current drive and says so, rather than inventing a waveform or failing the
    whole study.
    """
    d = str(sim.get("drive", "current") or "current")
    _log = log.warning if say else log.debug
    if d == "custom_current":
        _log("optimizer: the Simulation tab's excitation is an imposed "
             "custom waveform, which is not in the shared config — "
             "candidates are evaluated on the SINUSOIDAL current drive")
        return {"drive": "current"}
    if d == "pwm_voltage":
        # A PWM candidate needs ≥4 solve steps per carrier (the route refuses
        # less — the ripple would sit at its Nyquist edge and average out),
        # i.e. hundreds of steps per period plus a settle prefix, against the
        # optimizer's tens.  Measured 2026-09-02 on large reference die: 40 steps
        # over 26 carriers → every candidate 422'd and the study produced
        # nothing.  So the candidates are scored on the SINUSOIDAL current
        # drive at the same operating point, and the log says so; the PWM
        # deltas belong to the Configure passport (passport_pwm) and to the
        # Simulation tab, not to a geometry search.  OPT_ALLOW_PWM=1 keeps the
        # old behaviour for a deliberately long study.
        if (os.environ.get("OPT_ALLOW_PWM") or "").strip() == "1":
            # The carrier and the bus are the CONTROLLER's since 2026-09-24;
            # the retired simulation.v_bus / f_switch are only the fallback.
            try:
                from motor_ai_sim.inverter import drive_source as _DS
                _fc = _DS.resolve_carrier_for(default=True)["hz"]
                _vd = _DS.resolve_v_dc_for()["V"]
            except Exception:                               # noqa: BLE001
                _fc = _vd = None
            return {"drive": d,
                    "v_bus": float(_vd or sim.get("v_bus", 0.0) or 0.0),
                    "f_switch": float(_fc or sim.get("f_switch", 0.0) or 0.0)}
        _log("optimizer: the Simulation tab's excitation is the PWM "
             "inverter (f_switch %s Hz), which cannot be resolved at the "
             "optimizer's step count — candidates are evaluated on the "
             "SINUSOIDAL current drive at the same operating point "
             "(OPT_ALLOW_PWM=1 overrides)", sim.get("f_switch"))
        return {"drive": "current"}
    if d == "bldc_current":
        return {"drive": d, "i_block": float(sim.get("i_block", 0.0) or 0.0)}
    return {"drive": d}


def config_inputs(sim: Dict[str, Any]) -> Dict[str, Any]:
    """What an evaluation takes from the loaded machine's Simulation block because no caller passes it: the coupled eddy
    solve, the excitation with its parameters, how the eddy steady state is reached and how the torque is read.

    The key of a stored evaluation carries exactly this (``routes/optimization._eval_cache_key``): a switch that
    :func:`run_one` reads and the key does not hold lets a point solved with a block current be served for a sinusoidal one.
    A parameter that belongs to another source is left out, so writing it changes no key."""
    from motor_ai_sim.simulation.time_periodic import resolve_eddy_method
    from motor_ai_sim.simulation.virtual_work_torque import resolve_torque_method
    out = {"eddy": bool(sim.get("eddy", False)), **_excitation_args(sim, say=False),
           "eddy_method": resolve_eddy_method(None, sim), "torque_method": resolve_torque_method(None, sim)}
    if out["drive"] in ("voltage", "pwm_voltage"):
        out.update({k: float(sim.get(k, 0.0) or 0.0) for k in ("v_phase_peak", "v_delta_deg")})
    return out

# ── mesh budget for ONE candidate eval (triangles) ───────────────────────────
# The optimizer samples the whitelist without a range box, so a candidate can be
# buildable (passes validate_geometry) yet carry a DERIVED thin feature — a slot
# opening squeezed to um, a tooth pared to a knife edge — that makes the stator
# cell's q20 refinement cascade to 0.5-1 M triangles.  Measured on a real 230-
# eval auto run: 38 candidates burned the full 300 s _subprocess_eval cap and
# returned nothing.  Arming geo_mesh's process-scoped budget makes Triangle
# terminate promptly at a Steiner cap instead, so the same candidate is rejected
# in seconds with an error the run log and the reject chips can name ("mesh
# budget: ...", classified as "mesh").
#
# The value is chosen so a rejected candidate PROVABLY could not have solved
# inside the 300 s cap — a false reject silently removes a design from the
# search, which is worse than a slow eval.  The measured healthy P2 eval on the
# active design is ~25-60 k triangles in ~40 s for a 48-frame window, i.e.
# ~0.8 s per frame at ~30 k tris; at 400 k tris the frames alone extrapolate
# (linearly — FEM assembly+solve is superlinear, so this UNDERestimates) to
# ~500 s before the mesh build is even paid.  Every refine_proc caller shares
# the 300 s subprocess timeout, so the budget applies to all of them.
_MESH_TRI_BUDGET = 400_000


def _kernel():
    """Lazy singleton Kernel for this subprocess — build the module registry once."""
    global _KERNEL
    if _KERNEL is None:
        from motor_ai_sim.modules.kernel import Kernel
        _KERNEL = Kernel()
    return _KERNEL


def _coil_fit(geo: Dict[str, float]) -> tuple:
    """How many of the requested wires actually fit in the slot before the stack
    would cross the stator inner radius into the air gap.  Returns (n_fit,
    n_requested).  Mirrors the placement in cadquery_geometry.get_2d_polygons."""
    outer_r = float(geo.get("stator_diameter", 200.0)) / 2.0
    core_h  = float(geo.get("core_thickness", 5.6))
    slot_h  = float(geo.get("slot_height", 18.0))
    ins_w   = float(geo.get("insulation_thickness", 0.2))
    wire_dy = float(geo.get("wire_spacing_y", 0.13))
    wire_h  = float(geo.get("wire_height", 0.8))
    nw      = int(geo.get("num_wires_per_slot", 18))
    inner_r = outer_r - core_h - slot_h
    top_y_c = (outer_r - core_h) - ins_w - wire_dy / 2.0
    from motor_ai_sim.winding import wire_bore_margin_mm, bore_floor_offset_mm
    min_wire_r = inner_r + bore_floor_offset_mm(ins_w, wire_bore_margin_mm(geo))
    n_fit = 0
    for step in range(max(0, nw)):
        if top_y_c - step * (wire_h + wire_dy) - wire_h < min_wire_r:
            break
        n_fit += 1
    return n_fit, nw


def _eff_mesh_mm(base_geo, overrides, mesh_size_mm, min_size_mm, hi_fidelity):
    """The iron mesh size the solver refines a request to.  The solver first merges the request's
    override into the config geometry with ITS OWN ``merge_geo_override`` (which recomputes the derived
    fields - slot_width, radii, angles - from the primaries) and only then applies
    ``mesh_feature_floor_mm``; the same two steps here, so the recorded value is the solver's."""
    try:
        from motor_ai_sim.simulation.fem_solver_2d import mesh_feature_floor_mm
        from motor_ai_sim.simulation.geometry_2d import merge_geo_override
        geo = merge_geo_override(dict(base_geo or {}), dict(overrides or {}))
        floor = mesh_feature_floor_mm(geo, min_size_mm, hi_fidelity)
        return float(min(float(mesh_size_mm), floor)) if floor is not None else float(mesh_size_mm)
    except Exception:                                   # noqa: BLE001
        return None


def _eff_magnet_temp_c(magnet_temp_c):
    """The magnet temperature a run solves at (the request's, else the assigned card's own)."""
    try:
        from motor_ai_sim.simulation.fem_solver_2d import _run_magnet_temp_c
        return _run_magnet_temp_c(magnet_temp_c)
    except Exception:                                   # noqa: BLE001
        return None


def _component_mesh_for_run(cfg) -> Dict[str, Any]:
    """The machine's stored per-part mesh block, with the wire cell (``coil_rel``) of THIS run when the run carries one
    (``MOTRES_RUN_COIL_REL``, set by the route for a preset run whose wire cell is not the stored one; the stored settings are
    not written).  Absent or unreadable = the stored block, exactly as before."""
    cm = dict((cfg.get("mesh", {}) or {}).get("component_mesh") or {})
    raw = os.environ.get("MOTRES_RUN_COIL_REL")
    if raw:
        try:
            v = float(raw)
        except ValueError:
            v = 0.0
        if v > 0.0:
            cm["coil_rel"] = v
    return cm


def _coil_rel_solved(cfg) -> float:
    from motor_ai_sim.simulation.geo_mesh import snap_coil_rel
    v = snap_coil_rel(_component_mesh_for_run(cfg).get("coil_rel"))
    return float(v) if v > 0.0 else 1.0


def _candidate_source_projection(d, drag, rpm, rotor_heat_w):
    """Use physical static-search mean torque in the native shaft convention.

    The returned drag dict is local to this candidate; no ordinary result or
    shared shaft-convention implementation changes.
    """
    field_torque = float(d["T_avg_Nm"])
    power = d.get("static_search_power_balance")
    if not isinstance(power, dict):
        return field_torque, drag
    from motor_ai_sim import shaft_convention as sc
    from motor_ai_sim.simulation.sixth_static_2d import SixthStaticRefused
    k3d = 1.0 if d.get("k_3d") is None else float(d["k_3d"])
    if (sc.torque_side(d.get("torque_method")) != "rotor"
            or not math.isfinite(k3d) or abs(k3d - 1.0) > 1e-12):
        raise SixthStaticRefused(
            "static source-work projection requires rotor-side torque and k_3d=1")
    physical = float(power["physical_field_torque_avg_Nm"])
    if not math.isfinite(physical) or rpm <= 0.0 or physical <= 0.0 or field_torque <= 0.0:
        raise SixthStaticRefused(
            "static source-work projection supports finite positive-speed motoring only")
    return physical, {**drag, "side": "rotor", "rotor_in_field": True,
                      "rotor_embedded_W": float(rotor_heat_w),
                      "stator_embedded_W": 0.0}


def run_one(overrides: Dict[str, float], current_a: float, steps: int,
            coil_temp_c: float, n_periods: float = 1.0,
            gamma_deg: float = 0.0, mesh_size_mm: float = 4.0,
            min_size_mm: float = 0.3, n_sectors: int = -1,
            pole_copy=None, torque_filter: bool = False,
            gap_layers: Optional[float] = None, end_winding_factor: float = 0.0,
            rotor_eddy: bool = False, hi_fidelity: bool = False,
            structured_gap: bool = False, airgap_macro: bool = False,
            iron_template: bool = True, geo_mesh: bool = True,
            element_order: int = 2, rpm: float | None = None,
            n_parallel: int | None = None,
            connection: str | None = None,
            demag: bool | None = None,
            magnet_temp_c: float | None = None,
            sampling_purpose: Literal["standard", "optimization", "cogging_quality"] =
            "optimization",
            optimizer_candidate: bool = False,
            no_load: bool = False,
            report_demag_loss: bool = False) -> Dict[str, Any]:
    """Run the sliding-band transient for one candidate and return mean
    performance metrics (torque, efficiency, ripple, losses, mass).

    ``steps`` is the number of FEM frames actually computed; ``n_periods`` is the
    fraction of the electrical period swept.  For a cheap ripple-amplitude probe
    the scan uses n_periods=1/6 (one 6·k ripple cycle) with ~6 frames; a full
    refine uses n_periods=1 with more frames.

    ``optimizer_candidate`` (fixes A + B, 2026-09-24): the solve runs inside
    ``fem_solver_2d.optimizer_candidate_scope`` — no ψ_PM no-load probe (its
    Ld/Lq are not in this result) and the run's BASELINE d-axis instead of a
    per-candidate calibration when the geometry change cannot move it.  Default
    False = a standard solve with both probes, exactly as before; the result
    says which d-axis was used (``daxis_source`` / ``daxis_policy``).  Only an
    ``sampling_purpose="optimization"`` eval can be a candidate: a standard
    (final-validation) eval always keeps both probes and re-calibrates."""
    import numpy as np, json
    if sampling_purpose not in ("standard", "optimization", "cogging_quality"):
        raise ValueError("invalid sampling_purpose")
    optimizer_candidate = bool(optimizer_candidate) and sampling_purpose == "optimization"
    from motor_ai_sim.optimization.design_eval import build_params, _masses
    from motor_ai_sim.config import get_config

    cfg = get_config()
    # The candidate over the loaded machine through ``merge_geo_override`` (derived fields recomputed from the merged primaries, the optional keys
    # by ``merge_machine``), not a plain dict merge: the checks below must judge the machine the solver builds, and the solver merges the SAME
    # candidate (it travels as ``geo=``, below) with ``merge_geo_override`` and its default inference.  So the default here too: a candidate
    # inherits every registry key (the bore margin, a flat magnet, ...); the notch flag keeps its six-field rule on both sides.
    from motor_ai_sim.simulation.geometry_2d import merge_geo_override as _mgo_cand
    geo = _mgo_cand(dict(cfg.get("geometry", {})), dict(overrides or {}))

    # Geometry feasibility (winding fits the slot, …).  This used to CLAMP the
    # violating knob and solve the bound instead — which meant the caller got a
    # result for a machine it never asked for: a sweep of wire_height
    # 0.4/0.5/0.6 on a 6.6 mm slot with 10 conductors returned three points of
    # which the third was solved at 0.52 mm, and an optimizer draw above the
    # limit collapsed onto that same bound geometry, flattening the landscape
    # CMA-ES ranks on.  A design outside a closed-form bound is now REJECTED,
    # with the arithmetic in the message; the callers (sweep grid gate,
    # optimizer pre-fence) screen for this first, so reaching here means
    # something slipped past them and must not be quietly substituted.
    from motor_ai_sim.geometry_constraints import violation_message as _vmsg
    _why = _vmsg(geo)
    if _why:
        raise ValueError(_why)

    # Final safety: if the winding STILL can't fit even after clamping (e.g. an
    # absurd turn count at minimum wire height), the design is truly infeasible.
    n_fit, n_req = _coil_fit(geo)
    if n_fit < n_req:
        raise ValueError(
            f"infeasible winding: {n_req} turns cannot fit the slot even clamped")

    # REAL geometry check — the clamp above bounds one scalar at a time and
    # _coil_fit only counts wires; neither can see whether the finished regions
    # overlap.  A candidate whose magnets cut into the rotor iron, or whose two
    # coil sides share the same copper, still meshes and still returns a torque
    # — and that torque would be ranked against honest ones and could WIN the
    # descent.  Reject it here, before the subprocess pays for a mesh + N FEM
    # solves: the eval comes back {"ok": False, "error": ...} and the candidate
    # is dropped, exactly like an unconverged frame.  (The route-side gate in
    # get_fem_transient would also catch it; this is the cheap early exit and it
    # names the violations in the run log.)
    # The block magnet's own limits (magnet_width > 0 only; [] for every other machine): chamfer below half a side, the iron lip
    # over the block, the web between pockets, the OD margin - a candidate past them is dropped, not meshed.
    from motor_ai_sim.geometry_validation import rect_magnet_errors as _rect_errs
    _rerr = _rect_errs(geo)
    if _rerr:
        raise ValueError("block magnet: " + "; ".join(m for _f, m, _x in _rerr))
    from motor_ai_sim.geometry_validation import validate_geometry as _vgeo
    _vres = _vgeo(geo)
    if not _vres.ok:
        raise ValueError(_vres.summary())

    # k_end policy.  Default (0 = auto): recompute PER-POINT from each candidate's
    # geometry — a wider tooth has a longer end-turn and must cost more DC I²R
    # copper, so freezing one value across a geometry exploration would be wrong.
    # But an EXPLICIT pin from the Simulation tab is the engineer's statement
    # about their actual machine's end-winding (often measured), and the standing
    # rule is that every physics setting comes from the Simulation tab.  This
    # line used to zero the pin unconditionally, which meant (a) an optimizer
    # result could not be reproduced by pressing Run in Simulation with the pin
    # set, and (b) the optimizer's copper MASS (auto k_end) disagreed with the
    # panel's (pinned k_end) — the measured +2.9 % total-mass discrepancy at
    # pin 1.664 vs auto ≈ 1.72 on the 24s/28p.  The pin now flows through to the
    # solver AND the mass below, so loss, R and mass share one k_end either way.
    end_winding_factor = max(0.0, float(end_winding_factor or 0.0))
    # SPEED — one number for this eval, used BOTH for our own omega and by the
    # solver.  It used to be read here for omega while the solver read the same
    # global key for itself; correct only as long as nothing moved the config
    # between the two reads, and silently a different operating point when the
    # caller meant a candidate's own speed (docs/SOLVER_TRIALS_2026-07-30.md F2).
    # None = the active config's speed, so an omitted argument changes nothing.
    rpm = float(cfg.get("simulation", {}).get("rpm", 3950.0)) if rpm is None else float(rpm)
    omega = 2 * math.pi * rpm / 60.0

    # n_total ≈ n_steps_per_period · n_periods → pick n_steps_per_period so the
    # window holds exactly ``steps`` frames.
    nper = max(1e-3, float(n_periods))
    nspp = max(4, int(round(int(steps) / nper)))
    if no_load and abs(float(current_a)) > 0.0:
        raise ValueError("no_load needs a zero current")
    # P2 "high-fidelity ripple" self-consistency — MIRRORS the Simulation route
    # (routes/simulation.py get_fem_transient): element_order=2 needs the merged
    # structured belt and current-drive magnetostatics, so coerce the incompatible
    # options (force structured_gap; disable airgap_macro + demag; keep rotor_eddy
    # — P2 supports post-processed losses).  And since a P2 sector solve == the
    # full motor for ripple at ~S× lower cost, auto-use the natural symmetry
    # sector gcd(slots, poles) = num_seg when the caller left the full motor.
    _eo = int(element_order)
    _sg = bool(structured_gap); _am = bool(airgap_macro)
    # DEMAG — SINGLE SOURCE: the caller (the Simulation tab's toggle rides in
    # the sweep/optimize request, like the winding connection).  None = fall
    # back to the active config, which is what a bare in-process call means.
    # It used to read ONLY the config, and the checkbox never writes there: the
    # Simulation tab solved a de-rated machine while every sweep point solved a
    # full-strength one, and the two were compared as if they were the same.
    _sim = dict(cfg.get("simulation", {}) or {})
    _demag = bool(_sim.get("demag", False)) if demag is None else bool(demag)
    _ns = int(n_sectors)
    if _eo == 2:
        # NOTE: this used to also force _demag = False — stale since P2 demag
        # landed (a1aedad); it silently dropped demagnetisation from every P2
        # sweep, same bug class as routes/simulation e16c3ad. Only the two
        # genuinely-required coercions remain.
        _sg = True; _am = False
        if _ns <= 1:
            try:
                _sym = int(geo.get("num_seg")
                           or math.gcd(int(geo.get("num_slots", 1)),
                                       int(geo.get("num_poles", 1))) or 1)
                if _sym >= 2:
                    _ns = _sym
            except Exception:
                pass
    # Run the candidate THROUGH the kernel module solver.em_transient (the SAME
    # module the Simulation tab uses), inside this isolated subprocess. The module
    # -> get_fem_transient -> em_transient_eval; the geo override means it won't
    # touch the user's saved simulation. result.raw is the sliding-band dict.
    from motor_ai_sim.simulation import geo_mesh as _geo_mesh_mod
    from motor_ai_sim.simulation import fem_solver_2d as _fs_cand
    # Fix E provenance: which schedule the state this standard eval may
    # continue was solved at (read BEFORE the solve publishes its own).
    _across = (os.environ.get("SB_SEED_ACROSS_STEPS") == "1"
               and sampling_purpose == "cogging_quality")
    _parent_nspp = None
    if _across:
        try:
            _wm = _fs_cand._warm_cache_meta() or {}
            _parent_nspp = int((_wm.get("meta") or {}).get("nspp"))
        except Exception:                               # noqa: BLE001
            _parent_nspp = None
    _payload = {
        "n_steps_per_period": nspp, "n_periods": nper, "gamma_deg": float(gamma_deg),
        "sampling_purpose": sampling_purpose,
        "I_phase_rms": float(current_a), "rpm": float(rpm),
        # WINDING: omitted (None) = the active config's connection, exactly as
        # before.  Passed, the candidate is driven at ITS parallel paths — the
        # FEM only ever sees I_coil = I_phase / n_parallel (F3).
        **({} if n_parallel is None else {"n_parallel": int(n_parallel)}),
        **({} if connection is None else {"connection": str(connection)}),
        "mesh_size_mm": float(mesh_size_mm),
        "min_size_mm": float(min_size_mm), "n_sectors": int(_ns),
        "coil_temp_c": float(coil_temp_c), # None = the machine's saved Mesh setting (the route resolves it)
        "gap_layers": (None if gap_layers is None else float(gap_layers)),
        # MAGNET TEMPERATURE.  Omitted (None) = the assigned card exactly as the
        # library quotes it — what every study so far solved, so an omitted
        # argument changes no candidate's numbers.  Sent, every candidate is
        # ranked with its magnet at the SAME temperature, which is the only way
        # a comparison against a hot machine's torque means anything.
        **({} if magnet_temp_c is None
           else {"magnet_temp_c": float(magnet_temp_c)}),
        "end_winding_factor": float(end_winding_factor), "rotor_eddy": bool(rotor_eddy),
        "pole_copy": pole_copy, "torque_filter": bool(torque_filter),
        "hi_fidelity": bool(hi_fidelity),   # 2× slip nodes + finer mesh + gap layers → smoother raw torque
        "structured_gap": bool(_sg),   # belt gap mesh (Mesh tab "Structured") → honest ripple, ¼==full
        "airgap_macro": bool(_am),
        "iron_template": bool(iron_template),   # harmonic gap coupling (full ring): step-independent RAW ripple
        "geo_mesh": bool(geo_mesh),   # geometry-driven CDT mesh (Mesh tab) — same build as Simulation
        "element_order": int(_eo),   # 2 = P2 quadratic — the only basis

        # Ambient mesh/sim params the Simulation tab passes but the optimizer used to
        # omit (so get_fem_transient fell back to ITS defaults — e.g. outer_air 1.3 vs
        # Sim's 1.2). Pull them from the active design's config so the optimizer's
        # em_transient_eval call is IDENTICAL to Simulation's → a picked design
        # reproduces exactly when re-run in the Simulation tab.
        "outer_air_factor": float(cfg.get("mesh", {}).get("outer_air_factor", 1.2)),
        "stator_fillet_mm": 0.0,   # Simulation hardcodes 0 (native geometry, no tooth-tip smoothing)

        # ── the remaining PHYSICS switches, from the shared config ───────────
        # These have route defaults (eddy=False, drive="current"), and a
        # candidate that takes the default while the Simulation tab runs the
        # coupled eddy solve is a DIFFERENT machine: the coupled solve reports
        # the SOLVED copper loss (proximity crowding) instead of the analytic
        # one, which moves the efficiency the optimizer is ranking on.  Read
        # them from the config, which is where the Simulation tab now persists
        # every one of its switches.
        "eddy": bool(_sim.get("eddy", False)),
        # EXCITATION SOURCE, with its own parameters.  Each source's extras are
        # sent ONLY with that source: the route refuses a v_bus that arrives
        # with a current drive rather than ignore it, so passing them
        # unconditionally would 422 every ordinary candidate.
        #
        # custom_current cannot be reproduced here AT ALL — its waveform is up
        # to 20k samples and deliberately does not live in the shared config
        # (see routes/simulation.SimConfigPatch) — so a candidate falls back to
        # the sinusoidal current drive and SAYS SO in the log, rather than
        # inventing a waveform or failing the whole study.
        # NO-LOAD (opt-in, the sweep's "Cogging pp"): an UNEXCITED sinusoidal CURRENT
        # drive whatever the config says - no block current, no applied voltage, no PWM.
        **({"drive": "current"} if no_load else _excitation_args(_sim)),
        "v_phase_peak": (0.0 if no_load else float(_sim.get("v_phase_peak", 0.0) or 0.0)),
        "v_delta_deg": (0.0 if no_load else float(_sim.get("v_delta_deg", 0.0) or 0.0)),
        "demag": bool(_demag),   # per-element irreversible demag (doubles the frames)
        "component_mesh": json.dumps(_component_mesh_for_run(cfg)),
        "sliding_band": True, "fresh": True, "geo": json.dumps(overrides),
    }
    # The mesh budget and the candidate scope (fixes A + B) cover exactly this solve.  They are taken off again also when the
    # call raises: a caller in the same process (the kernel module, a test) otherwise went on with a candidate's settings, and
    # an ordinary simulation after it took the demag shortcut of a candidate.
    _geo_mesh_mod.set_tri_budget(_MESH_TRI_BUDGET)
    _cand_tok = _fs_cand._OPT_CANDIDATE.set(bool(optimizer_candidate))
    # DEMAG METHOD (owner 2026-10-04): an optimizer CANDIDATE evaluation
    # (sampling_purpose "optimization") takes the adaptive two-window demag
    # shortcut — explicitly, here and nowhere else; a standard / final-quality
    # evaluation (the verification of the chosen candidates) keeps the full
    # pre-pass.  The result says which (`qualified` False for the shortcut).
    _dm_tok = _fs_cand._TDM_DEMAG_REQUEST.set(
        "shortcut" if sampling_purpose == "optimization" else None)
    try:
        _out = _kernel().run("solver.em_transient", _payload)
    finally:
        _fs_cand._OPT_CANDIDATE.reset(_cand_tok)
        _fs_cand._TDM_DEMAG_REQUEST.reset(_dm_tok)
        _geo_mesh_mod.set_tri_budget(None)
    # TWO failure carriers, and both must be read.  The kernel ENVELOPE's ok is
    # False only when the module itself threw (Kernel.run's fault isolation);
    # when the module caught the solver's exception and degraded gracefully it
    # returns envelope ok=True carrying a ResultIR with ok=False + error — the
    # contract's documented "graceful failure so a crashed module degrades the
    # study instead of breaking it".  Reading only the envelope treated that as
    # a SUCCESS with an empty payload: `raw` is None, `d` fell back to {}, and
    # the first field access below died as a bare `KeyError: 'T_avg_Nm'`, which
    # is what the whole run then reported ("10 of 10 designs couldn't be built
    # ('T_avg_Nm')") — the real reason (a rejected mesh, an unbuildable
    # cross-section, a d-axis calibration failure) was thrown away at this line.
    if not _out.get("ok"):
        raise RuntimeError(_out.get("error") or "solver.em_transient failed")
    _res = _out.get("result")
    if _res is not None and not getattr(_res, "ok", True):
        raise RuntimeError(getattr(_res, "error", None)
                           or "solver.em_transient returned a failed result")
    d = getattr(_res, "raw", None) or {}
    # Nothing below can produce a meaningful number without the sliding-band
    # payload, and naming the missing key alone tells an engineer nothing about
    # WHY it is missing.  Say what happened.
    if not d:
        raise RuntimeError(
            "solver.em_transient returned no sliding-band payload (result.raw "
            "is empty) — the transient produced no frames for this candidate")

    _power_balance = d.get("static_search_power_balance")
    if (d.get("method") == "sixth_static_2d" and d.get("static_demag_state")
            and _fs_cand._STATIC_SEARCH_POWER_CORRECTION.get()
            and not isinstance(_power_balance, dict)):
        from motor_ai_sim.simulation.sixth_static_2d import SixthStaticRefused
        raise SixthStaticRefused("settled static search has no physical source-work balance")

    # The four fields every scored metric below is built from.  Checking them
    # together, by name, means a payload that is short of one says so in words
    # instead of surfacing as a bare `KeyError: 'T_avg_Nm'` in the run log — the
    # difference between "10 designs couldn't be built ('T_avg_Nm')" and a
    # sentence an engineer can act on.  Checked BEFORE the convergence stamp: a
    # payload without torque is reported as exactly that (it is rejected either
    # way; the stamp check below still refuses a scored payload without one).
    _need = ("T_avg_Nm", "P_cu_W", "P_fe_W", "P_mag_eddy_W")
    _miss = [k for k in _need if k not in d]
    if _miss:
        raise RuntimeError(
            "solver.em_transient returned a payload without {} — the transient "
            "produced {} frame(s) but no {} for them; the candidate cannot be "
            "scored.".format(", ".join(_miss), int(d.get("n_steps", 0) or 0),
                             "torque" if "T_avg_Nm" in _miss else "losses"))

    # ── nonlinear-solve honesty ──────────────────────────────────────────────
    # The Simulation card already refuses to present a window containing a frame
    # whose field never met its solver's convergence test (routes/simulation.py
    # "nonlinear_converged").  The optimizer read the SAME dict and ignored the
    # flag, so a candidate scored on an unconverged field could win a sweep, a
    # Pareto front or a descent step — the numbers below are averages over that
    # frame.  Treat it exactly like an infeasible build: raise, so the eval comes
    # back {"ok": False, "error": ...} and the candidate is DROPPED, never ranked.
    # The offending frame indices travel in the message so the run log names them
    # instead of saying "eval failed".
    if "picard_converged" not in d:
        raise RuntimeError("missing explicit picard_converged stamp — eval rejected")
    if d["picard_converged"] is not True:
        _bad = list(d.get("picard_unconverged_frames") or [])
        raise RuntimeError(
            "unconverged FEM frames {} of {} (max nonlinear resid {:.3g} vs tol "
            "{:.1e}) — eval rejected".format(
                _bad, int(d.get("n_steps", 0) or 0),
                float(d.get("picard_resid_max") or 0.0),
                float(d.get("picard_tol") or 0.0)))

    # ── mesh-build honesty ───────────────────────────────────────────────────
    # The mesher degrades gracefully on a build hiccup (template → gmsh, slot /
    # pole copy → standard build, structured gap → FREE gap) — right for an
    # interactive Simulation run, wrong inside a search: the build path moves
    # the raw ripple noise floor by percentage points, so two candidates built
    # differently are not comparable, and with a 5 % ripple gate one can pass
    # or fail on mesh path alone.  The solver now reports what actually built;
    # an eval whose structured gap silently became a free gap (P2 ripple lives
    # in that belt) or that fell through ANY build fallback is rejected like an
    # unconverged frame — dropped, never ranked.
    _bevents = list(d.get("mesh_build_events") or [])
    if _sg and ("structured_gap_effective" in d) \
            and not bool(d.get("structured_gap_effective")):
        raise RuntimeError(
            "structured gap requested but the build fell back to a FREE gap "
            "(%s) — the P2 ripple is not comparable with cleanly built "
            "candidates; eval rejected" % ("; ".join(_bevents) or "no detail"))
    if _bevents:
        raise RuntimeError(
            "mesh build degraded (%s) — this candidate's discretization "
            "differs from the others'; eval rejected" % "; ".join(_bevents))

    Tavg = float(d["T_avg_Nm"])
    cu = float(np.mean(d["P_cu_W"])); fe = float(np.mean(d["P_fe_W"]))
    mg = float(np.mean(d["P_mag_eddy_W"]))
    sh = float(np.mean(d.get("P_shaft_eddy_W", [0.0]) or [0.0]))   # solid-steel shaft eddy
    cu_ac = float(np.mean(d.get("P_cu_ac_W", [0.0]) or [0.0]))     # winding AC eddy/proximity
    cu_dc = float(d.get("P_cu_dc_W", cu - cu_ac))
    ploss = cu + fe + mg + sh
    pmech = Tavg * omega
    # Efficiency EXACTLY as the Simulation card reports it (e08f4af, 2026-08-04):
    # shaft out over shaft out + EVERY loss reported, with shaft out = T_avg·ω so
    # the row's own torque and power tiles reproduce its η by hand.  It used to
    # divide P_mech_avg_W by the solved terminal power P_elec_in_W, and that is
    # optimistic by construction: the 2-D circuit carries only the losses that
    # live INSIDE the field solve (active-length copper + solved eddy), while the
    # analytic iron loss and the end-winding copper are post-processed and never
    # cross its terminals — measured 295 W of the 150 mm card's 500 W, i.e. η
    # read 97.81 % where the same numbers say 96.34 %.  Compare rows and the
    # Simulation card are read against each other; two conventions is one too
    # many.  The solver's energy-balanced numbers stay below as diagnostics.
    _pe = float(d.get("P_elec_in_W", 0.0) or 0.0)
    _pm = float(d.get("P_mech_avg_W", 0.0) or 0.0)
    # WHICH WAY THE POWER FLOWS decides the efficiency formula — the sign of
    # the shaft power, exactly as the Simulation card does (routes/simulation
    # _build_transient_summary).  This used to be the motor formula ONLY, so
    # every GENERATOR operating point (pmech < 0) scored eff = 0 and was
    # rejected as "non-physical" — a generator sweep could never return a
    # single point (caught live 2026-08-20: 10/10 rejected at honest
    # operating points).  Generator numbers are then QUOTED POSITIVE, same
    # user rule as the card: torque density, Nm/kg and the optimizer's
    # metrics are built on magnitudes; the mode says which way it turns.
    if pmech > 0:
        eff = (pmech / (pmech + ploss)) if (pmech + ploss) > 0 else 0.0
        op_mode = "motor"
    elif pmech < 0:
        _p_in = -pmech
        eff = ((_p_in - ploss) / _p_in) if _p_in > max(ploss, 1.0) else 0.0
        op_mode = "generator"
        Tavg = abs(Tavg)
        pmech = abs(pmech)
    else:
        eff = 0.0
        op_mode = "motor"
    # THE SHAFT-SIDE CONVENTION (owner 2026-11-25, motor_ai_sim.shaft_convention):
    # the core loss is a shaft load, every loss counted (the sleeve too, as the
    # Simulation summary does).  An optimiser candidate has no 3-D passport, so
    # its torque stays the 2-D field torque (k = 1) and the row says so.  The
    # legacy arithmetic above is kept only to read the power-flow sign.
    from motor_ai_sim import shaft_convention as _SC
    sl = float(np.mean(d.get("P_sleeve_eddy_W", [0.0]) or [0.0]))
    ploss = cu + fe + mg + sh + sl
    _dr = _SC.drag_of_result(d, p_fe=fe, p_mag=mg, p_shaft=sh, p_sleeve=sl)
    _field_torque, _dr = _candidate_source_projection(
        d, _dr, rpm, mg + sh + sl)
    _bal = _SC.balance_of(_dr, t_field_nm=_field_torque, rpm=rpm, k=None, p_loss_w=ploss)
    op_mode = _bal["op_mode"]
    eff = _bal["efficiency"]
    pmech = _bal["P_mech_W"]
    Tavg = abs(_field_torque)
    _t_pm = _SC.per_mass_torque(_bal)
    # Same k_end as the loss/R path above — a pinned end-winding factor must
    # bill the copper mass too, exactly as the Simulation summary does (it
    # passes the solver's k_end_used into compute_masses).  Unpinned, that is
    # THIS candidate's built coil (owner 2026-10-30): a shorter stack keeps
    # the same end turns, so its copper mass and loss do not scale with L.
    try:
        k_end_used = float(d.get("end_winding_factor") or 0.0)
    except (TypeError, ValueError):
        k_end_used = 0.0
    if not (math.isfinite(k_end_used) and k_end_used > 0.0):
        k_end_used = float(end_winding_factor)
    mass = float(_masses(build_params(geo), geo,
                         k_end=k_end_used)["total"])
    # Voltage waveform quality — SAME helper as the Simulation summary, so the
    # optimizer's THD is byte-identical to the Simulation tab's.
    from motor_ai_sim.simulation.postproc import voltage_harmonics
    vh = voltage_harmonics(d)
    # Thermal loading and the speed constant, computed EXACTLY as the Simulation
    # summary does (routes/simulation.py): J = I_rms / n_parallel over ONE strand's
    # section, KV from the fundamental line voltage phasor.  Same formula → an
    # optimizer design and a Simulation run of it report the same number.
    # The SAME parallel-path count the solve used — argument first, then the
    # connection label, then the config.  Reading the config here while the
    # solver honoured an argument would report a J the run never had.
    if n_parallel is not None:
        _npar = max(1, int(n_parallel))
    elif connection is not None:
        from motor_ai_sim.winding import parse_connection as _pc
        _npar = max(1, _pc(connection)[0])
    else:
        _npar = max(1, int((cfg.get("winding", {}) or {}).get("n_parallel", 1) or 1))
    # …times the STRANDS IN HAND: each physical wire carries I_coil / k, so the
    # thermal-loading J the summary quotes divides by n_parallel × wire_parallel
    # (the same effective count the solve was run at).
    from motor_ai_sim.winding import wire_parallel_from_geo as _wp_geo
    _npar = _npar * _wp_geo(geo)
    _a_cond_mm2 = float(geo.get("wire_width", 0.0)) * float(geo.get("wire_height", 0.0))
    # TERMINAL CONNECTION of the solve (the route stamps it).  `current_a` is the
    # TERMINAL current the point was asked for; the winding carried it over
    # sqrt(3) in delta, and that is the current J coil is billed on.
    _delta = str(d.get("star_delta") or "star").lower().startswith("d")
    _i_wind = float(current_a) / (math.sqrt(3.0) if _delta else 1.0)
    j_coil = (_i_wind / _npar / _a_cond_mm2) if _a_cond_mm2 > 1e-9 else 0.0
    # Peak LINE voltage — the DC-bus sizing number.  Taken from the actual
    # line-to-line waveforms like the Simulation summary does, falling back to the
    # sqrt(3)*V_phase_peak identity only when the phase waveforms aren't returned.
    _vs = [d.get(k) for k in ("V_A", "V_B", "V_C")]
    if all(isinstance(v, (list, tuple)) and len(v) >= 4 for v in _vs) \
            and len({len(v) for v in _vs}) == 1:
        _va, _vb, _vc = (np.nan_to_num(np.asarray(v, float), nan=0.0, posinf=0.0, neginf=0.0)
                         for v in _vs)
        if _delta:
            # the winding IS the line, minus its zero-sequence part (the
            # triplen drives the circulating current and never reaches the
            # terminals) — same rule as the Simulation summary
            _v0 = (_va + _vb + _vc) / 3.0
            v_line_peak = float(max(np.max(np.abs(p)) for p in (_va - _v0, _vb - _v0, _vc - _v0)))
        else:
            v_line_peak = float(max(np.max(np.abs(p)) for p in (_va - _vb, _vb - _vc, _vc - _va)))
    else:
        v_line_peak = float(d["V_peak"]) * (1.0 if _delta else math.sqrt(3))
    # KV = rpm / V_line_peak — the max/max convention the Simulation tile and the
    # user's commercial FEM table use (bef2ed2, 2026-08-04).  It divided by the
    # FUNDAMENTAL line-to-line rms, which reads ~sqrt(2) higher and contradicted
    # a by-hand rpm / V_LINE PEAK check off the cell beside it (49.3 vs 34.7 on
    # the 150 mm at 4000 rpm).  Computed HERE, below v_line_peak, because that is
    # the number it now needs — it used to sit above the block that measures it.
    kv_line = (rpm / v_line_peak) if v_line_peak > 1.0 else 0.0
    return {
        "T_em_Nm": round(Tavg, 3), "efficiency": round(eff, 5),
        **({"method": d["method"], "fast2d": d.get("sixth_static_2d", {}),
            "inc_ldq": d.get("inc_ldq"),
            "psi_A_Wb": d.get("psi_A_Wb"),
            "psi_B_Wb": d.get("psi_B_Wb"),
            "psi_C_Wb": d.get("psi_C_Wb"),
            "demag_summary": d.get("demag_summary"),
            "demag_static": d.get("demag_static"),
            "demag_static_screen": d.get("demag_static_screen"),
            "static_demag_state": d.get("static_demag_state"),
            "static_search_power_balance": _power_balance,
            "search_loss_model": d.get("search_loss_model"),
            "P_rotor_eddy_honest_window": d.get("P_rotor_eddy_honest_window"),
            "sixth_strip_loss": d.get("sixth_strip_loss")}
           if d.get("method") == "sixth_static_2d" else {}),
        "op_mode": op_mode,     # derived from the power-flow sign (see above)
        "torque_per_mass_Nm_kg": round(_t_pm / mass, 4) if mass > 0 else 0.0,
        # the shaft-side convention of this row (motor_ai_sim.shaft_convention)
        **_SC.fields(_bal, _dr, None),
        "P_sleeve_W": round(sl, 1),
        "T_ripple_pct": (None if d.get("T_ripple_pct") is None
                         else round(float(d["T_ripple_pct"]), 2)),
        "T_ripple_pp_Nm": d.get("T_ripple_pp_Nm"),
        "P_loss_total_W": round(ploss, 1), "P_cu_W": round(cu, 1),
        "P_cu_dc_W": round(cu_dc, 1), "P_cu_ac_W": round(cu_ac, 1),
        "P_fe_W": round(fe, 1), "P_mag_W": round(mg, 1), "P_shaft_W": round(sh, 1),
        # Same loss split under the Simulation's OWN names, so a design carries one
        # vocabulary from the optimizer through the Compare table.
        "P_core_W": round(fe, 1),                 # laminated iron
        "P_stranded_W": round(cu, 1),             # copper
        "P_solid_W": round(mg + sh, 1),           # magnet + shaft eddy
        # MECHANICAL power = T_avg·ω, the same convention the Simulation card
        # adopted in e08f4af — the row's power tile IS its torque tile times
        # speed, so the two agree by inspection and η above is reproducible from
        # the row.  It used to report the solver's energy-balanced
        # P_mech_avg_W (P_elec_in − all losses); that number stays, below, as the
        # diagnostic it is.  The pair differ by the energy-balance residual
        # (~1 % on the 150 mm), which is exactly the gap that made a Compare row
        # contradict itself once η stopped dividing by the terminal power.
        "P_mech_W": round(pmech, 1),
        "P_mech_balance_W": round(_pm, 1),
        "P_elec_in_solved_W": round(_pe, 1),
        "J_coil_A_per_mm2": round(j_coil, 1),
        "KV_rpm_per_V_line": round(kv_line, 2),
        "power_per_mass_W_kg": round(pmech / mass, 1) if mass > 0 else 0.0,
        "loss_density_W_kg": round(ploss / mass, 1) if mass > 0 else 0.0,
        "mass_total_kg": round(mass, 3), "V_peak": round(float(d["V_peak"]), 1),
        # The end-winding factor this point was billed at (loss, R and mass),
        # and whose it was: "typed" = the Simulation pin, "coil" = this
        # candidate's own built coil.
        "k_end_used": round(k_end_used, 4) if k_end_used > 0.0 else None,
        "k_end_source": "typed" if float(end_winding_factor) > 0.0 else "coil",
        "V_line_peak_V": round(v_line_peak, 1),
        "I_phase_rms_A": round(float(current_a), 2),     # TERMINAL, as set
        "I_winding_rms_A": round(_i_wind, 2),
        "star_delta": ("delta" if _delta else "star"),
        "strand_bonding": str(d.get("strand_bonding") or "transposed"),
        "P_cu_circulating_W": round(float(d.get("P_cu_circulating_W") or 0.0), 1),
        "V1_phase_V": vh["V1_phase_V"], "THD_pct": vh["THD_pct"],
        "THD_LL_pct": vh["THD_LL_pct"], "V1_LL_V": vh.get("V1_LL_V", 0.0),
        "Kt_Nm_per_Arms": (round(Tavg / float(current_a), 4)
                           if float(current_a or 0.0) > 1e-9 else 0.0),
        # Convergence stamp, under the SAME names the Simulation summary uses.
        # Always True here (an unconverged window raised above) — it is carried
        # so a cached eval can be told apart from a pre-gate one, and so anything
        # downstream can assert on it rather than assume.
        "nonlinear_converged": True,
        "nonlinear_resid_max": float(d.get("picard_resid_max") or 0.0),
        "nonlinear_tol": float(d.get("picard_tol") or 0.0),
        # ── WHOSE STATE THIS POINT CONTINUED (user 2026-09-06) ─────────────
        # Under SB_SEED_FROM_PREVIOUS (sweeps/optimizer only) a point starts
        # from the previous point's settled eddy field and its Br ratchet map
        # instead of re-solving the warm-up march and a whole demag pre-pass
        # period — "the demagnetization pass is done once per sweep only".
        # The scan cache deliberately does NOT key on it (see
        # `_eval_cache_key`), so these three fields are how a stored point says
        # for itself what it was: which parent, and how many frames it skipped.
        "warm_seeded": bool(d.get("warm_seeded", False)),
        "demag_seeded": bool(d.get("demag_seeded", False)),
        "demag_seed_from": d.get("demag_seed_from"),
        # Where this point's magnet started, in words: a sweep point goes on from the magnet of the previous one (its loss can
        # only grow along the sweep), so its Br loss is not the loss of this design alone.  Absent when no demag was computed.
        **({"demag_start": ("previous_point" if d.get("demag_seeded")
                            else "undamaged")} if d.get("demag_summary") else {}),
        "eddy_warmup_frames": int(d.get("eddy_warmup_frames") or 0),
        "demag_prepass_frames": int(d.get("demag_prepass_frames") or 0),
        # Fix E: a standard eval allowed to continue a state solved at another
        # steps/period says so, and at which one (None = not allowed / no state).
        "warm_seed_across_steps_allowed": bool(_across),
        "warm_seed_parent_nspp": _parent_nspp,
        # ── DID THE EDDY TRANSIENT ACTUALLY SETTLE? (user, 2026-09-07) ─────
        # The frame count above only said what the warm-up COST.  In the
        # 90-point sweep of 2026-09-07 all 90 points read 57 frames — every
        # probe failed and every march ran to its one-shot cap — and the
        # points whose shaft tube sits closest to the field reported shaft
        # eddy losses of 504 / 3558 / 6652 W at neighbouring air gaps (magnet
        # 24 mm, gap 2.6 / 3.1 / 1.6 mm), which then drove η and P_loss on the
        # chart and were read as demagnetisation.  They were start-up values.
        # The point carries the verdict so the panel can flag it: an unsettled
        # point is still a point (it is NOT non-physical, `_nonphysical_result`
        # must not veto it), but a FLAGGED one.
        # The Coulomb gap self-check of THIS candidate (owner 2026-09-30:
        # candidates solve at their own gap layers — 1/side by default — and
        # are never refined; the flag says when the gap mesh limits the
        # ripple, and the winner's final re-solve applies the gap rule).
        "torque_method": d.get("torque_method"),
        "gap_layers_per_side": d.get("gap_layers_effective"),
        # the wire cell the mesher was given (snapped to its rungs; 1h when the block carries none): the sweep stamps from this
        "coil_rel_solved": _coil_rel_solved(cfg),
        # what the solver REALLY used (it snaps the step count to whole mesh nodes and raises the gap rows for some
        # options): the provenance a sweep stamps comes from these, not from the request
        "n_steps_per_period_solved": d.get("n_steps_per_period"),
        "steps_snapped": bool(d.get("steps_snapped", False)),
        "ripple_self_check_rel": (((d.get("coulomb_torque") or {})
                                   .get("layer_self_check") or {})
                                  .get("rel_to_ripple_scale")),
        "ripple_mesh_limited": (((d.get("coulomb_torque") or {})
                                 .get("layer_self_check") or {})
                                .get("ripple_mesh_limited")),
        # A winner's final re-solve ("cogging_quality") IS refined: the level
        # that passed rides with the point so Apply makes it the machine's
        # default (web: adoptGapLayers), with the one-line note.
        "gap_layers_persist": (d.get("gap_refinement") or {}).get("persist_gap_layers"),
        "gap_layers_note": d.get("gap_layers_note"),
        # True / False / None (UNKNOWN, e.g. an unmeasured voltage settle) —
        # never promoted to True (third Codex review); an older payload
        # without the key keeps the old reading
        "eddy_settled": (True if "eddy_settled" not in d else
                         (None if d["eddy_settled"] is None
                          else bool(d["eddy_settled"]))),
        "eddy_capped": bool(d.get("eddy_capped", False)),
        # ── IS THE REPORTED WINDOW A STEADY STATE, AND HOW WAS IT REACHED?
        # (second Codex review, 2026-10-03, finding 8).  `steady_state` False =
        # Br still moving in the reported period (a demag transient) or an
        # unsettled warm-up; `steady_state_note` says which, with the numbers.
        # `eddy_method` / `eddy_method_note` say whether TDM solved it or why it
        # was marched; `qualified` False = the experimental demag shortcut.
        # Carried verbatim (None when the solver did not say) so a stored point
        # can never read as a steady, qualified one by omission.
        "steady_state": (None if d.get("steady_state") is None
                         else bool(d["steady_state"])),
        "steady_state_note": d.get("steady_state_note"),
        "demag_warning": d.get("demag_warning"),
        "demag_settled": (None if d.get("demag_settled") is None
                          else bool(d["demag_settled"])),
        "eddy_method": d.get("eddy_method"),
        "eddy_method_requested": d.get("eddy_method_requested"),
        "eddy_method_note": d.get("eddy_method_note"),
        **({"eddy_method_fallback_reason": str(d["eddy_method_fallback_reason"])}
           if d.get("eddy_method_fallback_reason") else {}),
        "tdm_experimental": bool(d.get("tdm_experimental", False)),
        "qualified": (None if d.get("qualified") is None else bool(d["qualified"])),
        "eddy_settle_residual": d.get("eddy_settle_residual"),
        "eddy_settle_tol": d.get("eddy_settle_tol"),
        "cogging_sampling_purpose": d.get("cogging_sampling_purpose"),
        "cogging_target_raw_samples_per_cycle": d.get(
            "cogging_target_raw_samples_per_cycle"),
        "cogging_cycles_per_electrical_period": d.get(
            "cogging_cycles_per_electrical_period"),
        "cogging_min_required_steps_per_period": d.get(
            "cogging_min_required_steps_per_period"),
        "cogging_final_quality_min_required_steps_per_period": d.get(
            "cogging_final_quality_min_required_steps_per_period"),
        "cogging_raw_samples_per_cycle": d.get("cogging_raw_samples_per_cycle"),
        "cogging_sampling_sufficient": d.get("cogging_sampling_sufficient"),
        "cogging_sampling_final_quality_sufficient": d.get(
            "cogging_sampling_final_quality_sufficient"),
        "cogging_sampling_auto_raised": d.get("cogging_sampling_auto_raised"),
        "cogging_sampling_reason": d.get("cogging_sampling_reason"),
        # ── WHICH D-AXIS AND WHICH PROBES (fixes A + B, 2026-09-24) ──────────
        # "baseline" = the run's baseline calibration was reused (dimension-only
        # change); "calibrated" = this geometry measured its own; "manual" = a
        # pinned DAXIS.  `daxis_policy` says why, for candidates.
        "optimizer_candidate": bool(optimizer_candidate),
        "daxis_deg": d.get("daxis_deg"),
        "daxis_source": d.get("daxis_source"),
        "daxis_policy": d.get("daxis_policy"),
        "psi_pm_probe_skipped": bool((d.get("summary") or {})
                                     .get("psi_pm_probe_skipped", False)),
        # Opt-in (the Sweep's "Cogging pp" on a demag-on sweep): the irreversible magnet loss of THIS
        # loaded point, % of the Br volume (solver `demag_summary.loss_pct`).  Absent otherwise.
        **({"demag_loss_pct": (d.get("demag_summary") or {}).get("loss_pct"),
            # the share of the magnet area with Br factor < 0.99 at this eval's magnet temperature (the Descent's demag_max_pct reads it)
            "demag_share_pct": (d.get("demag_summary") or {}).get("area_below_099_pct")}
           if report_demag_loss else {}),
        # What a no-load run REALLY solved (the solver may snap the steps); absent otherwise,
        # so every loaded point's payload is what it always was.
        **({"no_load_provenance": {
            "drive": "current", "current_a": 0.0,
            "n_steps_reported": int(d.get("n_steps") or 0),
            "n_periods": float(nper),
            "steps_per_period_effective": (int(round(int(d.get("n_steps") or 0) / nper))
                                           if int(d.get("n_steps") or 0) > 0 else None),
            "rotor_eddy": bool(rotor_eddy), "demag": bool(_demag),
            "eddy": bool(_sim.get("eddy", False)),
            "gap_layers_effective": d.get("gap_layers_effective"),
            "n_sectors": int(_ns), "mesh_size_mm": float(mesh_size_mm),
            # The mesh and magnet temperature the solve USED, from the solver's own helpers (the
            # solve does not return them): the iron mesh it refines to, the resolved temperature.
            "mesh_size_effective_mm": _eff_mesh_mm(cfg.get("geometry"), overrides, mesh_size_mm, min_size_mm, hi_fidelity),
            "magnet_temp_c_effective": _eff_magnet_temp_c(magnet_temp_c)}} if no_load else {}),
    }


def _peak_memory_mb() -> Optional[float]:
    """The most memory this process ever held (MB), ``None`` where the system does not tell.  The final solves of a run read it
    from the first of them to know how many fit the memory together."""
    try:
        import resource
        import sys as _sys
        kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024.0 if _sys.platform == "darwin" else 1.0)
        return round(kb / 1024.0, 1)
    except Exception:  # noqa: BLE001 - not a POSIX system
        pass
    try:
        import psutil
        mi = psutil.Process().memory_info()
        return round(float(getattr(mi, "peak_wset", 0) or mi.rss) / 2.0 ** 20, 1)
    except Exception:  # noqa: BLE001 - only a figure for the planning
        return None


if __name__ == "__main__":
    import sys, json
    spec = json.loads(sys.stdin.read())
    try:
        if spec.get("materials"):               # what the run has instead of the machine's own materials
            from motor_ai_sim.material_context import set_request_materials
            set_request_materials(spec["materials"])
        from motor_ai_sim.optimization.fast2d_policy import evaluate
        res = evaluate(run_one, spec["overrides"], spec["current_a"],
                      spec.get("steps", 40), spec.get("coil_temp_c", 120.0),
                      fast2d=spec.get("fast2d", False),
                      search_profile=spec.get("search_profile", False),
                      n_periods=spec.get("n_periods", 1.0),
                      gamma_deg=spec.get("gamma_deg", 0.0),
                      mesh_size_mm=spec.get("mesh_size_mm", 4.0),
                      min_size_mm=spec.get("min_size_mm", 0.3),
                      n_sectors=spec.get("n_sectors", -1),
                      pole_copy=spec.get("pole_copy"),
                      torque_filter=spec.get("torque_filter", True),
                      gap_layers=spec.get("gap_layers"),
                      end_winding_factor=spec.get("end_winding_factor", 0.0),
                      rotor_eddy=spec.get("rotor_eddy", False),
                      hi_fidelity=spec.get("hi_fidelity", False),
                      structured_gap=spec.get("structured_gap", False),
                      airgap_macro=spec.get("airgap_macro", False),
                      iron_template=spec.get("iron_template", True),
                      geo_mesh=spec.get("geo_mesh", True),
                      element_order=spec.get("element_order", 2),
                      rpm=spec.get("rpm"),
                      n_parallel=spec.get("n_parallel"),
                      connection=spec.get("connection"),
                      demag=spec.get("demag"),
                      magnet_temp_c=spec.get("magnet_temp_c"),
                      sampling_purpose=spec.get("sampling_purpose", "optimization"),
                      optimizer_candidate=bool(spec.get("optimizer_candidate",
                                                        False)),
                      no_load=bool(spec.get("no_load", False)),
                      report_demag_loss=bool(spec.get("report_demag_loss", False)))
        res["peak_rss_mb"] = _peak_memory_mb()
        sys.stdout.write("@@RESULT@@" + json.dumps({"ok": True, "res": res}))
    except Exception as e:  # noqa: BLE001
        sys.stdout.write("@@RESULT@@" + json.dumps(
            {"ok": False, "error": str(e), "error_class": type(e).__name__}))
