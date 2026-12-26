from motor_ai_sim import run_currency


def _duty(summary):
    return {"runs": {"current": {"summary": summary, "recorded_at": "2026-01-01T00:00:00"}}}


def test_legacy_aluminium_run_is_superseded():
    why = run_currency.superseded(_duty({}), "current", {}, winding_card="Aluminium_1060")
    assert why == {"reason": "before_winding_material"}


def test_copper_run_is_not_superseded_for_material():
    assert run_currency.superseded(_duty({}), "current", {}, winding_card="copper") is None


def test_tagged_material_run_is_current():
    from motor_ai_sim.materials import get_conductor, winding_resistivity_stamp
    summary = winding_resistivity_stamp(get_conductor("Aluminium_1060"))
    assert run_currency.superseded(_duty(summary), "current", {}, winding_card="Aluminium_1060") is None


def test_changed_card_fingerprint_is_superseded():
    from motor_ai_sim.materials import get_conductor, winding_resistivity_stamp
    summary = winding_resistivity_stamp(get_conductor("Aluminium_1060"))
    summary["winding_resistivity_fingerprint"] = "legacy"
    assert run_currency.superseded(_duty(summary), "current", {}, winding_card="Aluminium_1060") == {
        "reason": "before_winding_material"}


def test_compact_em_run_keeps_inline_card_snapshot():
    from motor_ai_sim.duty_results import compact_em_run
    from motor_ai_sim.materials import ConductorMaterial, winding_resistivity_stamp
    stamp = winding_resistivity_stamp(ConductorMaterial(
        name="Aluminium_1060", sigma=30e6, thermal_alpha=0.006))
    compact = compact_em_run({"summary": stamp})
    assert compact["text"]["winding_resistivity_model"] == stamp["winding_resistivity_model"]
    assert compact["numbers"]["winding_sigma_s_per_m"] == 30e6
    assert compact["numbers"]["winding_alpha_per_k"] == 0.006


def test_a_card_the_library_lacks_never_breaks_the_catalogue_row():
    assert run_currency.superseded(_duty({}), "current", {}, winding_card="No_such_conductor") is None
    assert run_currency.view(_duty({}), "current", {}, winding_card="No_such_conductor") == {}


def test_copper_is_known_by_its_name_without_opening_the_library(monkeypatch):
    from motor_ai_sim import materials
    monkeypatch.setattr(materials, "get_conductor", lambda name: (_ for _ in ()).throw(AssertionError("library opened")))
    assert run_currency.superseded(_duty({}), "current", {}, winding_card="copper") is None


def test_copper_clad_aluminium_is_not_copper():
    from types import SimpleNamespace
    from motor_ai_sim.materials import is_copper_conductor
    assert not is_copper_conductor(SimpleNamespace(name="Copper_clad_Aluminium"))
    assert is_copper_conductor(SimpleNamespace(name="copper")) and is_copper_conductor(SimpleNamespace(name="Copper_C10200"))
