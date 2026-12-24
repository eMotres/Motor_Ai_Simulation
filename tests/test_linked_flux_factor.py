"""Torque, Kt, Km, EMF, KV and voltage carry the flux LINKED BY THE COILS in 3-D (physics review 2026-12-23, finding A5; owner
2026-12-24).

Until then the axial mean of the gap field INSIDE the stack stood for it.  The flux that leaves the magnets beyond the stack
end still enters the teeth from their end faces and is linked by the coils, so every such number of a short motor read 1 to
4 % low, the voltage on the unsafe side of the battery limit.  The linkage of a sheet is a straight line in the stack,
psi = a (L - d), hence k_link(L) = 1 - d / L with one end length per sheet."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from motor_ai_sim import end3d_factors as F
from motor_ai_sim import voltage_3d as V

GEO = {"num_seg": 4, "num_slots_per_segment": 6, "num_poles_per_segment": 5, "stator_diameter": 200.0, "motor_length": 50.0,
       "stator_inner_radius": 73.2, "air_gap": 0.65, "magnet_height": 16.6, "tooth_width": 13.2, "rotor_house_height": 2.0}
GAP = {"k_flux": 0.954, "k_flux_self": 0.963, "machine": "24s/20p OD 200", "stack_mm": 50.0, "k_flux_status": "verified",
       "k_flux_vs_L": {"37.5": 0.94, "50.0": 0.954, "100.0": 0.977}, "k_flux_vs_L_method": "own_mid_ratio"}


@pytest.fixture()
def records(monkeypatch):
    box = []
    monkeypatch.setattr(F, "_linkage_records", lambda: list(box))
    return box


def _rec(d=0.70, od=200.0, sheet=None, **kw):
    return {"machine": {"num_slots": 24, "num_poles": 20, "stator_od_mm": od}, "end_length_mm": d, "source": "3-D test record",
            "sheet": sheet if sheet is not None else {k: GEO[k] for k in F._SHEET_KEYS},
            "rows": [{"stack_mm": 50.0}, {"stack_mm": 100.0}], **kw}


# -- the end length ---------------------------------------------------------

def test_the_end_length_is_read_off_the_straight_line():
    from motor_ai_sim.simulation.static3d.end_effect import linkage_fit
    a, d = 1.268e-3, 0.71
    rows = [{"stack_mm": L, "psi_link_Wb": a * (L - d)} for L in (50.0, 75.0, 100.0)]
    f = linkage_fit(rows, pole_pitch_mm=12.0)
    assert f["verdict"] == "OK" and f["end_length_mm"] == pytest.approx(d, abs=1e-9)
    assert f["slope_Wb_per_mm"] == pytest.approx(a)
    assert linkage_fit(rows[:2], 12.0)["verdict"] == "TWO ROWS"
    # inside the end zone the two ends see each other: such a row stays out of the line
    short = [{"stack_mm": 10.0, "psi_link_Wb": a * 5.0}] + rows
    assert linkage_fit(short, 12.0)["end_length_mm"] == pytest.approx(d, abs=1e-9)


@pytest.mark.parametrize("rows", [
    [{"stack_mm": 50.0, "psi_link_Wb": 0.06}],                                                       # one length
    [{"stack_mm": 50.0, "psi_link_Wb": 0.060}, {"stack_mm": 55.0, "psi_link_Wb": 0.066}],            # too close
    [{"stack_mm": 50.0, "psi_link_Wb": 0.060}, {"stack_mm": 75.0, "psi_link_Wb": 0.095},
     {"stack_mm": 100.0, "psi_link_Wb": 0.121}],                                                     # no straight line
    [{"stack_mm": 50.0, "psi_link_Wb": None}, {"stack_mm": 100.0}],                                  # not computed
])
def test_without_a_straight_line_there_is_no_end_length(rows):
    from motor_ai_sim.simulation.static3d.end_effect import linkage_fit
    f = linkage_fit(rows, 12.0)
    assert f["end_length_mm"] is None and f["verdict"] == "NOT COMPUTED" and f["reason"]


# -- one applied factor -----------------------------------------------------

def test_the_applied_scalar_is_the_linked_flux_and_says_so(records):
    records.append(_rec())
    before = json.dumps(GAP, sort_keys=True)
    e = F.enrich(GAP, "fp", GEO)
    assert json.dumps(GAP, sort_keys=True) == before                                    # the stored block is not touched
    assert e["k_flux"] == pytest.approx(1 - 0.70 / 50.0) and e["k_flux_applied"] == "k_link"
    assert e["k_flux_gap"] == 0.954 and e["k_flux_gap_status"] == "verified" and "k_flux_status" not in e
    assert e["k_torque"] == e["k_flux"] and e["torque_basis"] == F.BASIS_LINK
    # the table is on the same basis, at the lengths the run had; the gap rows stay beside it
    tab, stale = F.k_flux_table(e)
    assert not stale and tab[50.0] == pytest.approx(e["k_flux"], abs=1e-5) and tab[100.0] == pytest.approx(0.993, abs=1e-5)
    assert e["k_flux_vs_L_raw"] == GAP["k_flux_vs_L"]
    assert F.enrich(e, "fp", GEO)["k_flux"] == e["k_flux"]                              # applied once


def test_the_runs_own_end_length_wins_over_a_record_and_a_measured_torque_factor_wins_for_torque(records):
    records.append(_rec())
    own = {**GAP, "link_end_length_mm": 0.60, "linkage": {"rows_mm": [50.0, 75.0, 100.0]}}
    e = F.enrich(own, "fp", GEO)
    assert e["k_flux"] == pytest.approx(1 - 0.60 / 50.0) and e["link_inherited"] is False
    e = F.enrich({**own, "k_T": 0.9999}, "fp", GEO)
    assert e["k_torque"] == 0.9999 and e["torque_basis"] == F.BASIS_MEASURED and e["k_flux"] == pytest.approx(0.988)


def test_without_an_end_length_the_gap_field_stays_and_is_named(records):
    e = F.enrich(GAP, "fp", GEO)
    assert e["k_flux"] == 0.954 and e["torque_basis"] == F.BASIS_FLUX and not F.is_linked(e)
    assert "gap field" in F.factor_name(e) and "not computed" in F.factor_name(e)
    records.append(_rec(od=150.0))                                                      # another machine
    assert F.enrich(GAP, "fp", GEO)["k_flux"] == 0.954


def test_another_sheet_of_the_size_borrows_the_length_and_says_so(records):
    records.append(_rec(sheet={"air_gap": 3.2, "magnet_height": 31.0}))
    e = F.enrich(GAP, "fp", GEO)
    assert e["k_flux"] == pytest.approx(0.986) and e["link_inherited"] is True and "another sheet" in e["link_note"]
    records.append(_rec(d=0.71))                                                        # its own sheet wins
    e = F.enrich(GAP, "fp", GEO)
    assert e["link_end_length_mm"] == 0.71 and e["link_inherited"] is False


def test_every_record_of_the_repository_is_its_own_straight_line():
    recs = F._linkage_records()
    assert recs, "config/end3d_linkage.json is empty or unreadable"
    for r in recs:
        rows = r["rows"]
        assert len(rows) >= 2 and r["source"] and set(r["sheet"]) == set(F._SHEET_KEYS)
        for q in rows:
            assert r["slope_Wb_per_mm"] * (q["stack_mm"] - r["end_length_mm"]) == pytest.approx(q["psi_Wb"], rel=0.003)
        assert 0.9 < F.k_link(r["end_length_mm"], rows[0]["stack_mm"]) < 1.0


# -- the lookup every run and every stored duty uses ------------------------

@pytest.fixture()
def store(monkeypatch):
    from motor_ai_sim import end3d_store
    from motor_ai_sim.routes import simulation as S
    box = {}
    monkeypatch.setattr(end3d_store, "load", lambda: dict(box))
    monkeypatch.setattr(S, "_geo_stack_mm", lambda geo=None: float((geo or {}).get("motor_length") or 0.0))
    return box


def test_the_lookup_of_every_run_and_duty_gives_the_linked_flux(store, records):
    from motor_ai_sim.routes import simulation as S
    store["mine"] = dict(GAP)
    records.append(_rec())
    assert S._end3d_lookup("mine", GEO)["k_flux"] == pytest.approx(0.986)
    # lent to another stack of the sheet: the length belongs to the sheet, the factor to the stack
    e = S._end3d_lookup("other", {**GEO, "motor_length": 100.0})
    assert e["inherited"] is True and e["k_flux"] == pytest.approx(0.993) and e["k_flux_gap"] == pytest.approx(0.977)


# -- voltages and KV: the current factor, once ------------------------------

def test_a_stamped_voltage_is_taken_back_to_2d_and_gets_the_current_factor():
    d = {"result": {"v_ll_peak_v": 95.4, "end3d_k": 0.954, "kv_rpm_per_v": 10.0 / 0.954}}
    p = V.peak(d, 0.986)
    assert p["v_2d"] == pytest.approx(100.0) and p["v"] == pytest.approx(98.6) and p["k"] == 0.986
    assert V.kv(d, 0.986)["v"] == pytest.approx(10.0 / 0.986)
    assert V.peak(d, None)["v"] == 95.4                                                  # no current record: as stored


def test_a_stored_motor_passport_is_read_by_the_same_rule(records):
    records.append(_rec())
    outer = {"slots": 24, "poles": 20, "geo": {"statorOR_mm": 100.0}, "passport": {"L0_mm": 50.0, "end3d": dict(GAP)}}
    new = F.linked_passport(outer)
    assert outer["passport"]["end3d"]["k_flux"] == 0.954 and new["passport"]["end3d"]["k_flux"] == pytest.approx(0.986)
    assert F.linked_passport({"passport": {"L0_mm": 50.0}}) == {"passport": {"L0_mm": 50.0}}               # 2-D stays 2-D


def test_the_factor_has_a_name(records):
    records.append(_rec())
    e = F.enrich(GAP, "fp", GEO)
    assert "linked by the coils" in F.factor_name(e) and "k_link = 0.9860" in F.basis_note(e["k_torque"], e["torque_basis"])
    assert "gap field" in F.factor_name(GAP)


# -- the linkage of the 3-D solution ----------------------------------------

def test_the_scalar_and_the_vector_solution_link_the_same_flux_for_the_same_field():
    """One uniform field written once in Stage A's scalar form (B at the quadrature points) and once as the curl of an edge
    field: both pairings with the winding's source field must give the same number."""
    from types import SimpleNamespace as NS

    from skfem import Basis, ElementTetP2, MeshTet
    from skfem.element import ElementTetN0

    from motor_ai_sim.simulation.static3d import loaded as LD
    from motor_ai_sim.simulation.static3d.winding3d import WindingT
    mesh = MeshTet.init_tensor(np.linspace(0.08, 0.12, 7), np.linspace(0.0, 0.04, 7), np.linspace(0.0, 0.05, 11))
    B0 = np.array([0.7, -0.2, 0.1])
    wt = WindingT(r_grid=np.linspace(0.095, 0.110, 31), th_grid=np.linspace(0.0, 0.5, 61),
                  Psi=np.outer(np.hanning(31), 1.0 + np.linspace(0.0, 1.0, 61)), stack_half_m=0.025, h_ew_m=0.012,
                  ew_shape="cosine", sector_rad=0.5)
    units = {"A": wt, "B": wt, "C": wt}
    sec = NS(n_sectors=4)

    p2 = Basis(mesh, ElementTetP2())

    class Scalar:
        basis = p2

        def B_quadrature(self, elements=None):
            b = Basis(mesh, ElementTetP2(), elements=elements)
            return np.broadcast_to(B0[:, None, None], (3,) + b.dx.shape), b.dx

    n0 = Basis(mesh, ElementTetN0(), quadrature=(p2.X, p2.W))
    A = n0.project(lambda x: 0.5 * np.array([B0[1] * x[2] - B0[2] * x[1], B0[2] * x[0] - B0[0] * x[2],
                                             B0[0] * x[1] - B0[1] * x[0]]))
    a = LD.coil_linkage(NS(sol=Scalar(), tm=NS(mesh=mesh), section=sec), units)
    b = LD.flux_linkage(NS(sol=NS(basis=n0, A=A), section=sec), units)
    assert a["A"] == pytest.approx(b["A"], rel=1e-6) and abs(a["A"]) > 0.0


def test_the_amplitude_is_free_of_the_rotor_position():
    from motor_ai_sim.simulation.static3d.loaded import linkage_amplitude
    for th in (0.0, 0.3, 1.1):
        lam = {ph: 0.05 * math.cos(th - i * 2 * math.pi / 3) + 0.01 for i, ph in enumerate("ABC")}
        assert linkage_amplitude(lam) == pytest.approx(0.05)
