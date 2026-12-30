"""The report of a take shows the numbers of a stored result row before and after (owner 2026-12-02: the rows read {} -> {} for a coupled result, whose numbers sit in
blocks).  Generic fixtures only."""
from __future__ import annotations

import json

import pytest

from motor_ai_sim import duty_results as dr
from motor_ai_sim import take_promote as tp
from motor_ai_sim import takes
from motor_ai_sim import workspace as W

DIE, CFG = "Generic Die 1", "L50"


def _coupled(torque, eff, t_wind):
    return dr.compact_coupled({"computed_at": "2026-12-02T10:00:00",
                               "coupling": {"point": {"rpm": 3000.0, "I_phase_rms": 40.0, "gamma_deg": 10.0},
                                            "em": {"torque_Nm": torque, "efficiency_pct": eff, "total_loss_W": 310.0, "copper_loss_W": 200.0},
                                            "limited": {"T_winding_C": t_wind}}})


def test_headline_reads_the_numbers_of_a_coupled_row():
    h = tp.headline(_coupled(5.5, 92.0, 111.0))
    assert h["em.torque_Nm"] == 5.5 and h["em.efficiency_pct"] == 92.0 and h["point.rpm"] == 3000.0 and h["point.I_phase_rms"] == 40.0
    assert "computed_at" not in h and len(h) <= tp.HEADLINE_MAX
    assert list(h)[0] == "em.torque_Nm"                                                      # torque first
    assert tp.headline({"torque_nm": 5.0, "efficiency_pct": 90.0}) == {"torque_nm": 5.0, "efficiency_pct": 90.0}      # a flat row as before
    assert tp.headline(None) == {} and tp.headline({}) == {}


@pytest.fixture()
def take(tmp_path, monkeypatch):
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setenv(W.ENV_SHARED_ROOT, str(tmp_path / "shared"))
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    t = takes.create(DIE, CFG, "config", "agent7@example.com", "x", "recompute", "fp")
    d = takes.layer_dir(t["id"])
    (d / "taken").mkdir(parents=True)

    def put(path, rows):
        path.write_text(json.dumps({"version": dr.VERSION, "results": {DIE: {CFG: rows}}, "history": {}}), encoding="utf-8")
    t["put"] = lambda before, after: (put(d / "taken" / "ledger.json", before), put(takes.ledger_path(t["id"]), after))
    return t


def test_the_report_lines_carry_the_numbers_for_changed_added_and_removed_rows(take):
    take["put"]({"peak": {"coupled": _coupled(5.0, 90.0, 100.0)}, "old": {"coupled": _coupled(1.0, 80.0, 90.0)}},
                {"peak": {"coupled": _coupled(5.5, 92.0, 111.0)}, "new": {"coupled": _coupled(7.0, 93.0, 120.0)}})
    rep = tp.report(take)
    by = {(r["duty"], r["status"]): r for r in rep["results"]}
    assert set(by) == {("peak", "changed"), ("old", "removed"), ("new", "added")}
    assert by[("peak", "changed")]["before"]["em.torque_Nm"] == 5.0 and by[("peak", "changed")]["after"]["em.torque_Nm"] == 5.5
    assert by[("old", "removed")]["before"]["em.torque_Nm"] == 1.0 and by[("old", "removed")]["after"] == {}
    assert by[("new", "added")]["after"]["em.efficiency_pct"] == 93.0 and by[("new", "added")]["before"] == {}
    line = next(ln for ln in rep["lines"] if "peak" in ln and "result" in ln)
    assert "em.torque_Nm" in line and "5.5" in line and "5.0" in line


def test_headline_keeps_the_numbers_an_approver_reads_even_when_the_cut_would_drop_them():
    row = {"numbers": {**{f"torque_{i}": float(i) for i in range(20)}, "efficiency": 91.0, "T_shaft_Nm": 5.2, "total_loss_W": 310.0,
                       "V_line_peak_solved_V": 48.0, "T_ripple_pct": 4.1, "current_density_Arms_mm2": 6.2}}
    h = tp.headline(row)
    for key in ("numbers.efficiency", "numbers.T_shaft_Nm", "numbers.total_loss_W", "numbers.V_line_peak_solved_V", "numbers.T_ripple_pct", "numbers.current_density_Arms_mm2"):
        assert key in h, (key, sorted(h))


def test_the_shaft_column_never_shows_watts():
    """A row of an electromagnetic run carries ``shaft_conv`` and a ``shaft_context`` in watts: neither is a torque."""
    row = {"numbers": {**{f"torque_{i}": float(i) for i in range(20)}, "shaft_conv": 1.0}, "shaft_context": {"P_torque_embedded_W": 2.023, "shaft_k3d": 0.96}}
    assert not any("shaft" in k for k in tp.headline(row))
    row["numbers"]["T_shaft_Nm"] = 0.61
    assert [k for k in tp.headline(row) if "shaft" in k] == ["numbers.T_shaft_Nm"]
