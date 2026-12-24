"""The stored bench inductances belong to a machine WITH its materials
(2026-12-24): the store was keyed by the geometry and the connection alone, so
after a new magnet or steel the old Ld, Lq and psi_PM went into the datasheet
and the factory test sheet.  No FEM here: the three probe solves are stubs.
"""
from __future__ import annotations

import json
import math

import pytest

from motor_ai_sim import materials
from motor_ai_sim.material_context import set_request_materials
from motor_ai_sim.routes import simulation as S


@pytest.fixture
def store(tmp_path, monkeypatch):
    p = tmp_path / ".bench_ldq.json"
    monkeypatch.setattr(S, "_bench_cache_path", lambda: p)
    monkeypatch.setattr(S, "_geometry_fingerprint", lambda *a, **k: "fp0")
    yield p
    set_request_materials(None)


@pytest.fixture
def probes(monkeypatch):
    """What the solves answer, as (psi_d, psi_q) in Wb at the 2 A probe."""
    from motor_ai_sim.simulation import fem_solver_2d as F
    ipk, pm = 2.0 * math.sqrt(2.0), [0.050]

    def _eval(*, gamma_deg, **_k):
        d = gamma_deg == 90.0
        return {"daxis_deg": 0.0, "i_q_A": 0.0 if d else ipk,
                "i_d_A": ipk if d else 0.0, "psi_q_Wb": 1e-3 * ipk,
                "psi_d_Wb": pm[0] + 0.8e-3 * ipk}
    monkeypatch.setattr(F, "em_transient_eval", _eval)
    monkeypatch.setattr(F, "noload_psi_pm", lambda *a, **k: (pm[0], 0.0))
    return pm


def _other(category, part):
    """Another card of the library than the one this machine carries."""
    from motor_ai_sim.config import get_material_assignments
    now = str(get_material_assignments().get(part))
    return next(n for n in materials._load()[category] if n != now)


@pytest.mark.parametrize("category, part", (("magnet", "magnet"),
                                            ("steel", "stator_core")))
def test_another_material_is_another_measurement(store, probes, category, part):
    first = S._bench_compute(None, "4P")
    assert S._bench_read("fp0", "4P")["psi_pm_mWb"] == first["psi_pm_mWb"] == 50.0
    set_request_materials({"assignment": {part: _other(category, part)}})
    assert S._bench_read("fp0", "4P") is None
    probes[0] = 0.054
    S._bench_compute(None, "4P")
    assert S._bench_read("fp0", "4P")["psi_pm_mWb"] == 54.0
    set_request_materials(None)
    assert S._bench_read("fp0", "4P")["psi_pm_mWb"] == 50.0
    assert len(json.loads(store.read_text(encoding="utf-8"))) == 2


def test_the_insulation_is_not_part_of_it(store, probes):
    S._bench_compute(None, "4P")
    set_request_materials({"assignment": {
        "slot_insulation": _other("insulator", "slot_insulation")}})
    assert S._bench_read("fp0", "4P") is not None
