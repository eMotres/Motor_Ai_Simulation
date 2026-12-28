"""Contract tests for the prepared 3-D source without a field solve."""
from __future__ import annotations

import pytest

from motor_ai_sim.field3d.coupled import Prepared3DSource
from motor_ai_sim.routes.coupled import _LoopCancelled
from motor_ai_sim.field3d.coupled_thermal import (
    CoupledSourceError, EM_TERMS, deposited_heat, heat_balance, loss_ledger,
    thermal_projection,
)


def _ledger(**changes):
    values = {key: 0.0 for key in EM_TERMS}
    values.update(copper_dc_slot=10.0, copper_dc_end=2.0)
    values.update(changes)
    return values


def _projection(values):
    return {"vertices": [[0, 0], [1, 0], [0, 1]], "triangles": [[0, 1, 2]],
            "domain_per_tri": [2], "loss_density_per_tri": [0],
            "represented_loss_nodes_W": dict(values),
            "end_turns_in_slot": True}


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, "bad", True])
def test_loss_ledger_rejects_bad_watts(bad):
    with pytest.raises(CoupledSourceError):
        loss_ledger(_ledger(copper_dc_slot=bad))


def test_loss_ledger_rejects_missing_and_unknown_terms():
    for bad in (dict(copper_dc_slot=1), _ledger(unclassified=1)):
        with pytest.raises(CoupledSourceError):
            loss_ledger(bad)


def test_projection_must_account_for_each_node():
    values = loss_ledger(_ledger())
    projection = _projection(values)
    assert thermal_projection(projection, values) == projection
    projection["represented_loss_nodes_W"]["copper_dc_end"] = 0
    with pytest.raises(CoupledSourceError):
        thermal_projection(projection, values)


def test_heat_balance_uses_independent_outflow():
    values = loss_ledger(_ledger())
    assert heat_balance(values, {"losses_total_W": 12, "heat_to_surroundings_W": 11.95})["relative_error"] < 0.005
    with pytest.raises(CoupledSourceError):
        heat_balance(values, {"losses_total_W": 12, "heat_to_surroundings_W": 11.9})


def test_deposition_rejects_correct_total_at_wrong_node():
    values = loss_ledger(_ledger())
    budget = {"deposited_by_tag_W": {1: 12.0},
              "bearing_in_map_W": 0, "added_shaft_W": 0}
    with pytest.raises(CoupledSourceError, match="misplaced winding"):
        deposited_heat(values, budget)


class _Prepared:
    def __init__(self):
        self.angles = []

    def solve_pass(self, **kw):
        self.angles.append(kw["n_angles"])
        values = _ledger()
        return {"summary": {"P_loss_total_W": 12, "nonlinear_converged": True},
                "losses_W": values, "thermal_projection": _projection(values)}


def test_prepared_source_uses_48_then_96_and_stops():
    prepared = _Prepared()
    stopped = [False]
    source = Prepared3DSource(prepared, lambda: stopped[0])
    source.solve_em(body={}, coil_temp_c=20, magnet_temp_c=20)
    source.request_final_pass()
    source.solve_em(body={}, coil_temp_c=50, magnet_temp_c=40)
    assert prepared.angles == [48, 96]
    stopped[0] = True
    with pytest.raises(_LoopCancelled):
        source.solve_em(body={}, coil_temp_c=50, magnet_temp_c=40)


def test_source_thermal_checks_each_pass_and_keeps_final_balance(monkeypatch):
    from motor_ai_sim.routes import thermal as th

    source = Prepared3DSource(_Prepared(), lambda: False)
    em = source.solve_em(body={}, coil_temp_c=20, magnet_temp_c=20)

    def fake_thermal(**kw):
        kw["_heat_balance_capture"].update(
            losses_total_W=12, heat_to_surroundings_W=11.96,
            bearing_generated_W=0, windage_gap_generated_W=0,
            windage_faces_generated_W=0, bearing_unmodelled_W=0,
            windage_unmodelled_W=0, bearing_in_map_W=0,
            added_shaft_W=0, deposited_by_tag_W={2: 12.0})
        return {"components": {"winding": {"avg": 55.0}}}

    monkeypatch.setattr(th, "solve_thermal_field", fake_thermal)
    result = source.solve_thermal(body={"I_phase_rms": 1}, cooling={},
                                  coil_temp_c=20, magnet_temp_c=20, rpm=1000,
                                  bearing_temp_c=None, em=em)
    assert result["field3d_heat_balance"]["ok"]
    assert source.latest_thermal is result

    def bad_thermal(**kw):
        fake_thermal(**kw)
        kw["_heat_balance_capture"]["heat_to_surroundings_W"] = 11.8
        return {"components": {}}

    monkeypatch.setattr(th, "solve_thermal_field", bad_thermal)
    with pytest.raises(CoupledSourceError, match="heat balance"):
        source.solve_thermal(body={"I_phase_rms": 1}, cooling={},
                             coil_temp_c=20, magnet_temp_c=20, rpm=1000,
                             bearing_temp_c=None, em=em)


def test_wrapper_prepares_once_writes_96_and_preserves_limit_snapshot(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from motor_ai_sim import coupled_loss_source
    from motor_ai_sim.field3d import coupled as adapter
    from motor_ai_sim.simulation.static3d import engine

    class Prepared(_Prepared):
        retained_state = {"buffers": {"mesh": 100}, "peak_bytes": 200,
                          "peak_kind": "bounded"}

        def __init__(self):
            super().__init__()
            self.writes = self.closes = 0

        def write_final(self, out, em):
            self.writes += 1
            assert em["n_angles"] == 96

        def close(self):
            self.closes += 1

    prepared = Prepared()
    calls = []
    masses = {"mass_components": {"stator": 1.0}, "part_states": {}}
    monkeypatch.setattr(adapter, "_masses", lambda geometry: masses)
    monkeypatch.setattr(engine, "prepare_coupled",
                        lambda spec, **kw: calls.append(spec) or prepared,
                        raising=False)

    def fake_thermal(self, **kw):
        self.latest_thermal = {"components": {"winding": {"avg": 55.0}}}
        self.latest_balance = {"ok": True, "relative_error": 0.0}
        self.balances.append(self.latest_balance)
        return self.latest_thermal

    monkeypatch.setattr(Prepared3DSource, "solve_thermal", fake_thermal)

    def fake_loop(source, body, authorization=None):
        assert body["coupled_limits"]["origin"] == {"winding": "snapshot"}
        assert body["thermal_settings"] == {"cooling_mode": "air"}
        source.solve_em(body=body, coil_temp_c=20, magnet_temp_c=20)
        assert all(source.latest_em["summary"][key] == value for key, value in masses.items())
        source.solve_thermal(body=body, cooling={}, coil_temp_c=20,
                             magnet_temp_c=20, rpm=1000, bearing_temp_c=None,
                             em=source.latest_em)
        source.request_final_pass()
        source.solve_em(body=body, coil_temp_c=50, magnet_temp_c=40)
        source.solve_thermal(body=body, cooling={}, coil_temp_c=50,
                             magnet_temp_c=40, rpm=1000, bearing_temp_c=None,
                             em=source.latest_em)
        return {"coupling": {"converged": True, "mode": "steady",
                             "continuous_rating": {"I_cont_A_rms": 1.5}}}

    monkeypatch.setattr(coupled_loss_source, "run_with_source", fake_loop)
    limits = {"winding_continuous_c": 120, "winding_peak_c": 150,
              "magnet_c": 100, "application": "example",
              "origin": {"winding": "snapshot"}}
    spec = {"settings": {"coupled": {"solve_to": "continuous",
                                       "thermal_settings": {"cooling_mode": "air"},
                                       "limits": limits}},
            "inputs": {"current_A_rms": 2, "rpm": 1000},
            "geometry": {"stator_diameter": 40}, "head": {"run_id": "stub"}}
    out = SimpleNamespace(folder=tmp_path, doc={})
    adapter.solve(spec, out, lambda *a, **k: None, lambda: False)
    assert len(calls) == 1 and prepared.angles == [48, 96]
    assert prepared.writes == prepared.closes == 1
    import json
    saved = json.loads((tmp_path / "thermal.json").read_text())
    assert saved["continuous_rating"]["I_cont_A_rms"] == 1.5


def test_wrapper_refuses_missing_prepared_capability(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from motor_ai_sim.field3d import coupled as adapter
    from motor_ai_sim.simulation.static3d import engine

    monkeypatch.setattr(engine, "prepare_coupled", None, raising=False)
    spec = {"settings": {"coupled": {"solve_to": "steady",
                                       "thermal_settings": {},
                                       "limits": {"winding_continuous_c": 120,
                                                  "winding_peak_c": 150,
                                                  "magnet_c": 100,
                                                  "application": "example"}}},
            "inputs": {"current_A_rms": 2}, "geometry": {}, "head": {}}
    out = SimpleNamespace(folder=tmp_path, doc={})
    with pytest.raises(CoupledSourceError, match="prepare_coupled"):
        adapter.solve(spec, out, lambda *a, **k: None, lambda: False)
    assert not (tmp_path / "thermal.json").exists()


def test_wrapper_failure_closes_session_without_writing(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from motor_ai_sim import coupled_loss_source
    from motor_ai_sim.field3d import coupled as adapter
    from motor_ai_sim.simulation.static3d import engine

    class Prepared:
        retained_state = {"buffers": {"mesh": 100}, "peak_bytes": 200,
                          "peak_kind": "bounded"}
        closed = 0
        writes = 0

        def solve_pass(self, **kw):
            raise RuntimeError("stub field failure")

        def write_final(self, out, em):
            self.writes += 1

        def close(self):
            self.closed += 1

    prepared = Prepared()
    monkeypatch.setattr(engine, "prepare_coupled", lambda *a, **k: prepared,
                        raising=False)
    monkeypatch.setattr(coupled_loss_source, "run_with_source",
                        lambda source, body: source.solve_em(
                            body=body, coil_temp_c=20, magnet_temp_c=20))
    spec = {"settings": {"coupled": {"solve_to": "steady",
                                       "thermal_settings": {},
                                       "limits": {"winding_continuous_c": 120,
                                                  "winding_peak_c": 150,
                                                  "magnet_c": 100,
                                                  "application": "example"}}},
            "inputs": {"current_A_rms": 2}, "geometry": {}, "head": {}}
    with pytest.raises(RuntimeError, match="stub field failure"):
        adapter.solve(spec, SimpleNamespace(folder=tmp_path, doc={}),
                      lambda *a, **k: None, lambda: False)
    assert prepared.closed == 1 and prepared.writes == 0
    assert not (tmp_path / "thermal.json").exists()
