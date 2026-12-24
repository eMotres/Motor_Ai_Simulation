"""A stored evaluation is used again only by the solver, the material cards and the excitation that made it.

The key of ``.scan_cache.jsonl`` held the inputs of a solve and a version number raised by hand.  The number was not raised when
the solver changed (the resistance in the voltage equation, the loop loss of a delta, the end-winding factor of a candidate), a
material card is only NAMED by the configuration, and the switches the evaluation reads from the Simulation block itself (the
coupled eddy solve, the excitation) were nowhere in the key.
"""
from __future__ import annotations

import copy

import pytest
import yaml

from motor_ai_sim import coil_build as CB
from motor_ai_sim import materials as ML
from motor_ai_sim.optimization import physics_stamp as PS
from motor_ai_sim.routes import optimization as O


@pytest.fixture(autouse=True)
def _fresh():
    PS.forget_for_tests()
    yield
    PS.forget_for_tests()


def _key():
    PS.forget_for_tests()
    return O._eval_cache_key({"tooth_width": 3.0}, 10.0, 48, 80.0, 1.0, 0.0, 1.2, 0.12, 2, None, False, "fp")


def _with_sim(monkeypatch, **sim):
    cfg = copy.deepcopy(dict(O.get_config()))
    cfg["simulation"] = {**dict(cfg.get("simulation") or {}), "drive": "current", "eddy": True, **sim}
    monkeypatch.setattr(O, "get_config", lambda *a, **k: cfg)
    return _key()


# ── the solver ───────────────────────────────────────────────────────────────
def test_a_changed_solver_source_is_another_key(monkeypatch, tmp_path):
    src = tmp_path / "fem_solver_2d.py"
    src.write_text("R = R_phase / n_parallel\n", encoding="utf-8")
    monkeypatch.setattr(PS, "solver_modules", lambda: {"motor_ai_sim.simulation.fem_solver_2d": src})
    before = _key()
    assert _key() == before                                            # the same program: the point is reused
    src.write_bytes(b"R = R_phase / n_parallel\r\n")
    assert _key() == before                                            # the line ends of a checkout are not physics
    src.write_text("R = R_phase\n", encoding="utf-8")
    assert _key() != before


def test_a_comment_or_a_docstring_keeps_the_computed_points():
    """A release that only explains the solver better must not throw the stored points away."""
    code = b'def r(a, b):\n    return a / b\n\n\nclass K:\n    x = 1.0\n'
    told = (b'"""What this module is."""\r\n# the resistance of one path\r\ndef r(a, b):\r\n    """a by b."""\r\n\r\n'
            b'    return (a /    # both in ohm\r\n            b)\r\n\r\nclass K:\r\n    "a class"\r\n    x = 1.0\r\n')
    assert PS._program(code) == PS._program(told) == PS._program(b"\xef\xbb\xbf" + code)
    for other in (code.replace(b"a / b", b"a * b"), code.replace(b"1.0", b"1.01"), code.replace(b"x = ", b"y = "),
                  code.replace(b"    return", b"    a = 2\n    return")):
        assert PS._program(other) != PS._program(code)
    assert PS._program(b"def (:\r\n") == b"def (:\n"                    # not Python: as it stands


def test_the_digest_covers_what_an_evaluation_computes_with():
    short = {m[len("motor_ai_sim."):] for m in PS.solver_modules()}
    for name in ("optimization.refine_proc", "optimization.design_eval", "routes.simulation", "simulation.fem_solver_2d",
                 "simulation.mesher", "simulation.geo_mesh", "simulation.rotor_window", "simulation.losses",
                 "simulation.time_periodic", "simulation.demag", "simulation.postproc", "simulation.virtual_work_torque",
                 "simulation.geometry_2d", "geometry.motor_geometry", "geometry_validation", "geometry_constraints",
                 "cadquery_geometry", "coil_build", "winding", "winding_sets", "masses", "materials", "core_loss_surface",
                 "part_states", "mesh_settings", "shaft_convention"):
        assert name in short, name


def test_a_release_of_pages_and_accounts_keeps_the_computed_points():
    short = {m[len("motor_ai_sim."):] for m in PS.solver_modules()}
    for name in ("routes.family", "routes.optimization", "routes.mechanical", "duty_results", "run_history", "jobs",
                 "workspace", "report", "auth"):
        assert name not in short, name


def test_an_import_inside_a_function_or_over_several_lines_counts(tmp_path):
    text = ("import json, motor_ai_sim.winding as w\n"
            "from . import losses, demag as _d   # a comment, with commas\n"
            "def f():\n"
            "    from motor_ai_sim.simulation.sb_domains import (\n"
            "        a, b as c,   # two\n"
            "        d)\n"
            "    from ..masses import total\n")
    got = set(PS._imports("motor_ai_sim.simulation.x", tmp_path / "x.py", text))
    assert {"motor_ai_sim.winding", "motor_ai_sim.simulation.losses", "motor_ai_sim.simulation.demag",
            "motor_ai_sim.simulation.sb_domains", "motor_ai_sim.simulation.sb_domains.b",
            "motor_ai_sim.simulation.sb_domains.d", "motor_ai_sim.masses"} <= got


# ── the material cards ───────────────────────────────────────────────────────
def test_an_edited_material_card_is_another_key(monkeypatch):
    real = ML.resolve_assigned
    edited = {"on": False}

    def card(part, name):
        c = real(part, name)
        if part == "magnet" and edited["on"]:
            c = copy.copy(c)
            c.Br = 0.97 * float(getattr(c, "Br", 1.0) or 1.0)
        return c
    monkeypatch.setattr(ML, "resolve_assigned", card)
    before = _key()
    assert _key() == before
    edited["on"] = True                                                # the same name, another remanence
    assert _key() != before


def test_a_card_that_cannot_be_read_gives_a_key_and_not_an_error(monkeypatch):
    before = _key()

    def gone(part, name):
        raise KeyError(name)
    monkeypatch.setattr(ML, "resolve_assigned", gone)
    assert _key() != before


# ── what the evaluation reads from the Simulation block ──────────────────────
def test_the_excitation_and_the_eddy_solve_are_part_of_the_key(monkeypatch):
    sine = _with_sim(monkeypatch)
    keys = [sine, _with_sim(monkeypatch, eddy=False),
            _with_sim(monkeypatch, drive="bldc_current", i_block=10.0),
            _with_sim(monkeypatch, drive="bldc_current", i_block=20.0),
            _with_sim(monkeypatch, drive="voltage", v_phase_peak=30.0),
            _with_sim(monkeypatch, drive="voltage", v_phase_peak=40.0),
            _with_sim(monkeypatch, eddy_method="march")]
    assert len(set(keys)) == len(keys)


def test_a_parameter_of_another_source_changes_no_key(monkeypatch):
    sine = _with_sim(monkeypatch)
    assert _with_sim(monkeypatch, v_phase_peak=123.0, v_delta_deg=5.0, i_block=7.0) == sine
    # a source the evaluation replaces by the sinusoidal current is the sinusoidal current
    assert _with_sim(monkeypatch, drive="custom_current") == sine


# ── the stored sweep ─────────────────────────────────────────────────────────
def test_a_sweep_of_another_solver_does_not_seed_the_cache(monkeypatch):
    full = {"n_sectors": 2, "gap_layers": 1, "end_winding": 0.0, "rotor_eddy": False, "hi_fidelity": False,
            "structured_gap": False, "airgap_macro": False, "iron_template": True, "geo_mesh": True, "element_order": 2,
            "demag": False, "cfg_fp": "fp", "sampling_purpose": "optimization", "coil_temp_c": 120.0}
    result = {"points": [{"feasible": True, "current_a": 10.0, "gamma_deg": 0.0, "overrides": {"tooth_width": 2.0},
                          "T_em_Nm": 1.0, "shaft_convention": O._SHAFT_CONVENTION}],
              "steps_per_period": 48, "scan_params": dict(full)}
    cache = {}
    monkeypatch.setattr(O, "_EVAL_CACHE", cache)
    monkeypatch.setattr(O, "_store_eval", lambda k, v: cache.setdefault(k, v))
    with O._scan_lock:
        saved = O._scan_state.get("result")
        O._scan_state["result"] = result
    try:
        assert O.seed_cache(O.SeedCacheRequest())["seeded"] == 0       # a sweep that does not name its solver
        result["scan_params"]["physics"] = {**PS.identity(), "solver": "0" * 16}
        out = O.seed_cache(O.SeedCacheRequest())
        assert out["seeded"] == 0 and "another version of the solver" in out["error"] and cache == {}
        result["scan_params"]["physics"] = PS.identity()
        assert O.seed_cache(O.SeedCacheRequest())["seeded"] == 1
    finally:
        with O._scan_lock:
            O._scan_state["result"] = saved


# ── the coil of the configuration ────────────────────────────────────────────
def test_the_configurations_own_coil_is_part_of_the_key(monkeypatch, tmp_path):
    """Two configurations of one sheet with other bend radii have another copper length; the sibling without edits keeps the
    key of a machine without a name, and a candidate the edits do not apply to carries no tag."""
    from motor_ai_sim.routes import family as fam
    geo = {k: v for k, v in dict(O.get_config().get("geometry") or {}).items() if v is not None}
    die = tmp_path / "dies" / "sheet"
    die.mkdir(parents=True)
    for name, doc in (("die", {"name": "sheet", "geometry": geo}), ("plain", {"name": "plain", "die": "sheet"}),
                      ("bent", {"name": "bent", "die": "sheet", "coil_overrides": {"wire_beng_r": 2.0}}),
                      ("wide", {"name": "wide", "die": "sheet", "coil_overrides": {"wire_beng_r": 2.5}})):
        (die / (name + ".yaml")).write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(fam, "_DIES_DIR", tmp_path / "dies")

    def key(config, **ov):
        CB.clear_cache()
        ctx = {"die": "sheet", "config": config} if config else {}
        monkeypatch.setattr(CB, "context_with_source", lambda: (ctx, "workspace"))
        PS.forget_for_tests()
        return O._eval_cache_key({"magnet_height": 0.9 * float(geo["magnet_height"]), **ov}, 10.0, 48, 80.0, 1.0, 0.0, 1.2,
                                 0.12, 2, None, False, "fp")
    assert key("plain") == key(None)
    assert len({key("plain"), key("bent"), key("wide")}) == 3
    other_tooth = {"tooth_width": 0.9 * float(geo["tooth_width"])}        # the coil inputs differ from the stored machine's
    assert key("bent", **other_tooth) == key("plain", **other_tooth)
