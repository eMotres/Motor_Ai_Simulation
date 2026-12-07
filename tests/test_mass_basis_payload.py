"""``fem_transient`` summary: the ``mass_basis`` label never names the loaded machine for a request with its own geometry."""
from motor_ai_sim import run_target
from motor_ai_sim.modules import motor_mass
from motor_ai_sim.routes import simulation as sim


def _stub(monkeypatch):
    monkeypatch.setattr(run_target, "job_machine", lambda: {"die": "DIE A", "config": "CFG A"})

    def fake(summary, die, cfg, **kw):
        summary.update(mass_basis="%s / %s" % (die, cfg), mass_partial=False, mass_full_kg=7.5)
        return summary
    monkeypatch.setattr(motor_mass, "stamp_run_summary", fake)


def _stamp(geo):
    s = {"mass_total_kg": 5.0}
    sim._stamp_full_mass(s, T=1.0, p_mech=1.0, p_cu_dc=1.0, p_loss=1.0, geo_override=geo)
    return s


def test_label_names_the_loaded_machine_without_a_payload(monkeypatch):
    _stub(monkeypatch)
    s = _stamp(None)
    assert s["mass_basis"] == "DIE A / CFG A" and s["mass_full_kg"] == 7.5


def test_label_is_left_out_when_the_request_carries_its_own_geometry(monkeypatch):
    _stub(monkeypatch)
    s = _stamp({"stack_length_mm": 50.0})
    assert "mass_basis" not in s and s["mass_full_kg"] == 7.5
