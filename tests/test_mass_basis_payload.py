"""``fem_transient`` summary: a request with the geometry of ANOTHER machine gets no full mass (and no label naming the loaded one)."""
from motor_ai_sim import run_target
from motor_ai_sim.modules import motor_mass
from motor_ai_sim.routes import simulation as sim


def _stub(monkeypatch, other):
    monkeypatch.setattr(run_target, "job_machine", lambda: {"die": "DIE A", "config": "CFG A"})

    def fake(summary, die, cfg, **kw):
        summary.update(mass_basis="%s / %s" % (die, cfg), mass_partial=False, mass_full_kg=7.5)
        return summary
    monkeypatch.setattr(motor_mass, "stamp_run_summary", fake)
    monkeypatch.setattr(sim, "_payload_is_another_machine", lambda geo: other)


def _stamp(geo):
    s = {"mass_total_kg": 5.0}
    sim._stamp_full_mass(s, T=1.0, p_mech=1.0, p_cu_dc=1.0, p_loss=1.0, geo_override=geo)
    return s


def test_no_payload_is_stamped_as_before(monkeypatch):
    _stub(monkeypatch, True)
    s = _stamp(None)
    assert s["mass_basis"] == "DIE A / CFG A" and s["mass_full_kg"] == 7.5


def test_payload_of_another_machine_is_partial_without_full_mass_or_label(monkeypatch):
    _stub(monkeypatch, True)
    s = _stamp({"stack_length_mm": 50.0})
    assert s["mass_partial"] is True and s["mass_total_kg"] == 5.0
    assert "mass_basis" not in s and "mass_full_kg" not in s and s["mass_partial_reason"]


def test_payload_equal_to_the_loaded_machine_is_stamped(monkeypatch):
    _stub(monkeypatch, False)
    s = _stamp({"stack_length_mm": 50.0})
    assert s["mass_basis"] == "DIE A / CFG A" and s["mass_full_kg"] == 7.5


def test_fingerprint_helper_treats_a_changed_geometry_as_another_machine(monkeypatch):
    monkeypatch.setattr(sim, "_geometry_fingerprint", lambda g=None: "fp-b" if g else "fp-a")
    assert sim._payload_is_another_machine({"x": 1}) is True
    monkeypatch.setattr(sim, "_geometry_fingerprint", lambda g=None: "fp-a")
    assert sim._payload_is_another_machine({"x": 1}) is False


def test_a_stack_length_change_alone_keeps_the_full_mass(monkeypatch):
    monkeypatch.setattr(sim, "_geometry_snapshot", lambda: ({}, {"motor_length": 50.0, "stator_diameter": 200.0}))
    monkeypatch.setattr(sim, "_geometry_fingerprint",
                        lambda g=None: "fp:%s:%s" % ((g or {}).get("motor_length", 50.0), (g or {}).get("stator_diameter", 200.0)))
    assert sim._payload_is_another_machine({"motor_length": 75.0, "stator_diameter": 200.0}) is False
    assert sim._payload_is_another_machine({"motor_length": 75.0, "stator_diameter": 205.0}) is True
