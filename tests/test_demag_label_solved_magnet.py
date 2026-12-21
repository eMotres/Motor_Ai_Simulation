"""The demag block names the magnet the run SOLVED and bills its energy on the solved geometry (2026-12-21).

Reported by US . crhf75 on payload-only ``get_fem_transient`` runs of a motor with N52UH_150C magnets: ``summary.magnet_card`` said
N52UH_150C, the ``demag`` block said F52SH_120C (the live config's magnet) and ``energy_total_J`` was 2.86 J for two different motors
(the live machine's magnet area and stack).  ``_demag_with_grade`` read both from the live config instead of the request's ``mat=`` /
``geo=``.  The name also drives the coupled loop's KV walk to 20 C (``routes/coupled.py``: the card's dBr/dT), so it is pinned there too.
"""
from __future__ import annotations

import json
import math

import pytest

SOLVED = "N52UH_150C"


@pytest.fixture()
def live():
    from motor_ai_sim.config import get_config
    cfg = get_config()
    live_magnet = str((cfg.get("materials") or {}).get("magnet") or "")
    assert live_magnet and live_magnet != SOLVED, "the test needs a live magnet other than the override's"
    return live_magnet, dict(cfg.get("geometry") or {})


@pytest.fixture()
def override():
    from motor_ai_sim.material_context import get_request_materials, set_request_materials
    before = get_request_materials()
    set_request_materials({"assignment": {"magnet": SOLVED}})
    yield
    set_request_materials(before)


def _energy(card, geo):
    from motor_ai_sim.masses import cad_areas_m2
    from motor_ai_sim.optimization.design_eval import build_params
    bh = float(card.Br) ** 2 / (4.0 * 4e-7 * math.pi * float(getattr(card, "mu_rec", 1.05)))
    return bh * float(cad_areas_m2(geo)["magnet"]) * float(build_params(geo).stack_length)


def test_under_a_mat_override_the_block_names_the_solved_magnet_and_bills_its_energy(live, override):
    from motor_ai_sim.materials import get_material
    from motor_ai_sim.routes.simulation import _demag_with_grade
    _, geo = live
    out = _demag_with_grade({"bh_kept_vol_pct": 99.0}, geo)
    assert out["magnet_name"] == SOLVED
    assert out["grade_nominal"] == 52.0 and out["grade_effective"] == pytest.approx(51.5, abs=0.05)
    want = _energy(get_material("magnet", SOLVED), geo)
    assert out["energy_total_J"] == pytest.approx(round(want, 2), abs=0.006)
    assert out["energy_lost_J"] == pytest.approx(round(want * 0.01, 3), abs=0.0006)


def test_the_energy_follows_the_solved_geometry_not_the_live_one(live, override):
    from motor_ai_sim.routes.simulation import _demag_with_grade
    _, geo = live
    e1 = _demag_with_grade({"bh_kept_vol_pct": 100.0}, geo)["energy_total_J"]
    longer = dict(geo, motor_length=2.0 * float(geo["motor_length"]))
    e2 = _demag_with_grade({"bh_kept_vol_pct": 100.0}, longer)["energy_total_J"]
    assert e2 == pytest.approx(2.0 * e1, rel=0.01)


def test_without_an_override_the_live_machine_is_the_solved_one_as_before(live):
    from motor_ai_sim.materials import get_material
    from motor_ai_sim.routes.simulation import _demag_with_grade
    live_magnet, geo = live
    out = _demag_with_grade({"bh_kept_vol_pct": 100.0}, geo)
    assert out["magnet_name"] == live_magnet
    assert out["energy_total_J"] == pytest.approx(round(_energy(get_material("magnet", live_magnet), geo), 2), abs=0.006)
    # a call without the geometry still bills the live one (the old behaviour)
    assert _demag_with_grade({"bh_kept_vol_pct": 100.0})["energy_total_J"] == out["energy_total_J"]


def test_a_block_without_the_kept_fraction_gets_no_grade_and_no_energy(override):
    from motor_ai_sim.routes.simulation import _demag_with_grade
    out = _demag_with_grade({"loss_pct": 0.0})
    assert "grade_nominal" not in out and "energy_total_J" not in out
    assert _demag_with_grade(None) is None


# ── the coupled loop's KV walk to 20 C reads the name off this block ─────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from motor_ai_sim.api import app
    return TestClient(app)


def test_the_coupled_kv_walk_uses_the_solved_magnets_card_under_a_mat_override(client, monkeypatch, live):
    """``/api/coupled/run`` with ``mat`` naming another magnet: the EM summary's demag block is built by the REAL
    ``_demag_with_grade`` inside the run (the request's material context is the run's), and the KV at 20 C is walked on THAT card."""
    from tests.test_coupled_cold_constants import COLD_SUMMARY, LOOP_BODY, _fake
    from motor_ai_sim.report import kv_at_magnet_temp
    from motor_ai_sim.routes import coupled as cp
    from motor_ai_sim.routes import simulation as sim

    live_magnet, _ = live
    want, _ = kv_at_magnet_temp(50.0, SOLVED, cp.COLD_CONSTANTS_C)
    wrong, _ = kv_at_magnet_temp(50.0, live_magnet, cp.COLD_CONSTANTS_C)
    assert want is not None, "the solved card carries no dBr/dT"
    assert wrong is None or abs(want - wrong) > 1e-6, "the two cards walk alike: the test could not tell them apart"

    _fake(monkeypatch, summary=COLD_SUMMARY)
    em = cp._em_run

    def _em_with_real_demag(body, **k):
        out = em(body, **k)
        out["summary"]["demag"] = sim._demag_with_grade({"bh_kept_vol_pct": 100.0})
        return out
    monkeypatch.setattr(cp, "_em_run", _em_with_real_demag, raising=True)

    r = client.post("/api/coupled/run", json={**LOOP_BODY, "max_iter": 2, "tol_k": 1.0,
                                              "mat": json.dumps({"assignment": {"magnet": SOLVED}})})
    assert r.status_code == 200, r.text[:800]
    k = r.json()["coupling"]["constants_20c"]
    assert k["magnet_grade"] == SOLVED
    assert k["kv_walked"] is True
    assert k["two_d"]["KV_noload_rpm_per_V_line"] == pytest.approx(want, abs=1e-5)
