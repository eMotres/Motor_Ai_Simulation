"""The parts list of a generated model names the parts of THIS motor.

A factory buys from ``<motor>_BOM.csv / .xlsx``.  Its texts were written for the first motor of the family (40 mm, 2.5 x 0.6 mm wire,
one steel, one bearing) and stayed the same for every other one.  Found 2026-12-24.  The dump below is made up from public numbers;
the dumps of real models are private data (tests/test_cad_bom.py).
"""
from __future__ import annotations

import copy

import pytest

from motor_ai_sim.cad import bom

CARDS = {
    "20SW1200": dict(density=7650, stacking_factor=0.95, description="Shougang 20SW1200 - non-oriented electrical steel, 0.20 mm, NEV series"),
    "B15AHV950M": dict(density=7600, stacking_factor=0.92, description="Baosteel B15AHV950M - non-oriented electrical steel, 0.15 mm"),
    "F52SH": dict(category="magnet", density=7600, temperature_c=20, description="Sintered NdFeB 52SH - 20 C card"),
    "Ferrite_F45": dict(category="magnet", density=4900, temperature_c=20, description="Sintered hard ferrite F45 - 20 C card"),
    "copper": dict(density=8940, description="Pure copper"), "Aluminium": dict(density=2800, description="Aluminium wire"),
    "polyimide": dict(density=1420), "Aluminium_6061": dict(density=2700), "Steel_42CrMo4_QT": dict(density=7720)}
MATS = {"Core": "20SW1200", "RotorCore": "20SW1200", "Magnet": "F52SH", "Coil": "copper", "Shaft": "Steel", "Screw": "18-8 Stainless Steel",
        "Bearing_outer_ring": "Steel (bearing)"}
PARAMS = dict(motor_length=10.0, stator_up_r=15.0, stator_down_r=8.9, rotor_up_r=8.7, rotor_down_r=4.9, rotor_house_height=1.0, shaft_height=2.0,
              shaft_seat_r=3.9, num_seg=2, rotor_poles=14, magnet_lamination=0, magnet_edge_fillet=0.2, wire_width=2.0, wire_height=0.55,
              insulation_thickness=0.05, num_wires_per_slot=6, bearing_d=6.0, bearing_D=13.0, bearing_B=3.5, bearing_ball_count=9, bearing_ball_d=1.6,
              shaft_flat_w=3.0, shaft_flat_len=4.0, shaft_chamfer=0.3, bolt_d=2.5, holder_screw_l=16.0, screw_shank_d=2.5, screw_head_d=4.5,
              screw_head_h=2.5, screw_socket_af=2.0, holder_bolt_r=11.0, sleeve_thickness=0)


def _entry(label, volume, bbox, n=1, base=None, linked=None):
    return dict(name=label, label=label, type="PartDesign::Body", parent=None, linked=linked, base=base, state=[], n_solids=n, volume=volume * n,
                area=1.0, bbox=bbox, com=[0, 0, 0], solid_volumes=[volume] * n)


def _dump(**params):
    p = {**PARAMS, **params}
    coil = p["wire_width"] * p["wire_height"] * p["num_wires_per_slot"] * 50.0             # 50 mm per turn
    ring = lambda r, z: [-r, -r, 0.0, r, r, z]
    return dict(model="X.FCStd", freecad_version="1.1.3", meta={}, params=p, entries=[
        _entry("Core", 2512.0, ring(15.0, 10.0)), _entry("RotorCore", 875.4, ring(8.7, 10.0)),
        _entry("Magnet", 72.05, [-1.0, 4.7, 0.0, 1.0, 8.6, 10.0]), _entry("MagnetArray", 72.05, ring(8.6, 10.0), 14, base="Magnet"),
        _entry("Coil", coil, [-4.0, 9.0, -3.0, 4.0, 13.0, 13.0]), _entry("Coils", coil, ring(13.0, 13.0), 6, base="Coil"),
        _entry("Shaft", 900.0, ring(3.9, 30.0)),
        _entry("Bearing_outer_ring", 130.0, ring(6.5, 3.5)), _entry("Bearing_inner_ring", 80.0, ring(4.0, 3.5)),
        _entry("Bearing_ball", 2.14, [0, 0, 0, 1.6, 1.6, 1.6]), _entry("Balls", 2.14, ring(5.5, 1.6), 9, base="Bearing_ball"),
        _entry("Bearing_back", 230.0, ring(6.5, 3.5), linked="Bearing_618_8"),
        _entry("Screw", 60.0, [0, 0, 0, 4.5, 4.5, 18.5]), _entry("Screws", 60.0, ring(13.0, 18.5), 6, base="Screw")])


def lines(dump=None, **over):
    inputs = dict(die="X", config="L10", motor_id="X_L10", materials=dict(MATS), cards=CARDS, wire_stock=[],
                  winding=dict(connection="2S", n_coils_per_phase=4), sim_materials=dict(stator_core="20SW1200", rotor_core="20SW1200", magnet="F52SH"),
                  sim_components=[], sim_total_kg=0.0, sim_source="test")
    inputs.update(over)
    b = bom.build_bom(copy.deepcopy(dump or _dump()), inputs)
    return {l["key"]: l for l in b["lines"]}, b


@pytest.mark.parametrize("w,h,text", [(2.0, 0.55, "2 x 0.55 mm"), (3.5, 0.25, "3.5 x 0.25 mm"), (2.5, 0.6, "2.5 x 0.6 mm"), (7.0, 0.35, "7 x 0.35 mm")])
def test_the_wire_size_keeps_its_digits(w, h, text):
    k, _ = lines(_dump(wire_width=w, wire_height=h, insulation_thickness=0.035))
    assert "6 turns of %s bare wire (enamel 0.035 mm per side)" % text in k["coils"]["dimensions"]
    assert k["wire"]["dimensions"].startswith(text + " bare") and "0.035 per side" in k["wire"]["dimensions"]
    assert k["coils"]["total_mass_g"] == pytest.approx(6 * (w * h * 300.0 * 8940 + 300.0 * ((w + .07) * (h + .07) - w * h) * 1420) * 1e-6, abs=2e-3)


def test_each_lamination_is_of_its_own_steel():
    k, b = lines(sim_materials=dict(stator_core="20SW1200", rotor_core="B15AHV950M", magnet="F52SH"))
    s, r = k["stator_lam"], k["rotor_lam"]
    assert (s["qty"], r["qty"]) == (48, 61) and "sheet 0.20 mm" in s["dimensions"] and "sheet 0.15 mm" in r["dimensions"]    # 10 x 0.95 / 0.2, 10 x 0.92 / 0.15
    assert s["total_mass_g"] == pytest.approx(2512.0 * 0.95 * 7650e-6, abs=5e-3) and r["total_mass_g"] == pytest.approx(875.4 * 0.92 * 7600e-6, abs=5e-3)
    assert "Shougang 20SW1200" in s["source"] and "Baosteel B15AHV950M" in r["source"]                    # the maker of the card, not a fixed one
    assert not any("JFE" in str(l["source"]) for l in b["lines"])


def test_a_steel_without_a_card_is_named_and_nothing_more():
    k, _ = lines(sim_materials=dict(stator_core="M330", magnet="F52SH"))
    assert k["stator_lam"]["source"] == "simulation material card M330" and k["rotor_lam"]["material"] == "M330"


@pytest.mark.parametrize("card,words,rho", [("F52SH", "sintered NdFeB", 7600), ("Ferrite_F45", "sintered ferrite", 4900)])
def test_the_magnet_is_the_magnet_of_the_motor(card, words, rho):
    k, _ = lines(sim_materials=dict(stator_core="20SW1200", magnet=card))
    m = k["magnets"]
    assert m["part"].startswith("Permanent magnet (" + words) and m["source"] == "simulation magnet card %s (data at 20 C)" % card
    assert m["total_mass_g"] == pytest.approx(14 * 72.05 * rho * 1e-6, abs=2e-3)


def test_an_aluminium_winding_is_not_called_copper():
    from motor_ai_sim.modules import motor_mass as MM
    stock = [dict(code="1", spec="SFT-AIW 0.55*2", thickness_mm=0.55, width_mm=2.0, insulation="AIW", stock_kg=5.6)]
    k, _ = lines(materials=dict(MATS, Coil="Aluminium"), wire_stock=stock)
    assert k["coils"]["material"].startswith("Aluminium,") and k["wire"]["part"].startswith("Enamelled flat aluminium wire")
    assert k["wire"]["material"].startswith("Aluminium,") and k["wire"]["source"].startswith("no matching item")          # the stock is copper wire
    got = MM._BOM_COIL.search(k["coils"]["notes"])                                                       # the full mass reads the enamel from here
    assert float(got.group(1)) == pytest.approx(6 * 330.0 * 2800e-6, abs=5e-3) and float(got.group(2)) > 0
    c, _ = lines(wire_stock=stock, wire_stock_date="2026-12-01")
    assert MM._BOM_COIL.search(c["coils"]["notes"]) and c["wire"]["source"] == "stock item 1 (SFT-AIW 0.55*2), 5.6 kg in stock on 2026-12-01"
    assert lines(wire_stock=stock)[0]["wire"]["source"].endswith("5.6 kg in stock")                        # no date is better than a false one


def test_coils_per_phase_and_the_explained_areas_are_counted():
    comps = [dict(name="Copper windings (Cu)", mass_kg=0.015), dict(name="Shaft (Steel)", mass_kg=0.003)]
    k, b = lines(sim_components=comps, sim_total_kg=0.018)
    assert "(single-layer, 2 per phase)" in k["coils"]["notes"]
    text = " ".join(b["comparison"]["explain"])
    assert "slot conductor (79 mm2 x stack)" in text and "tube of 36 mm2 section" in text                 # 12 legs x 6 x 1.1; pi (3.9^2 - 1.9^2)
    assert "hollow tube 36 mm2 x stack" in k["shaft"]["notes"]
    d = _dump()
    coils = next(e for e in d["entries"] if e["label"] == "Coils")
    coils["n_solids"] = 12
    assert "(single-layer, 4 per phase)" in lines(d)[0]["coils"]["notes"]


CARD_50 = dict(d=50, D=65, B=7, seals="shields", C_kn=6.76, C0_kn=6.8, n_limit_grease_rpm=12000, catalog=dict(manufacturer="SKF", part_number="61810-2Z"))
SIZE_50 = dict(bearing_d=50.0, bearing_D=65.0, bearing_B=7.0)


def test_the_bearing_is_the_card_of_the_motor():
    b = lines(_dump(**SIZE_50), bearing_card=CARD_50, bearing_card_names=["61810-2Z", "61810-2Z"])[0]["bearings"]
    assert b["part"] == "Ball bearing 61810-2Z (50 x 65 x 7, SKF, non-contact shields)" and b["qty"] == 2
    assert "card 61810-2Z in bearings_library.yaml (C 6.76 kN" in b["source"] and "618/8" not in str(b)


@pytest.mark.parametrize("size,name", [((8.0, 16.0, 4.0), "618/8-2Z"), ((35.0, 44.0, 5.0), "61707-2RS1"), ((6.0, 13.0, 3.5), "to be specified")])
def test_without_a_card_the_size_decides(size, name):
    k, b = lines(_dump(**dict(zip(("bearing_d", "bearing_D", "bearing_B"), size))))
    text = "%g x %g x %g" % size
    assert k["bearings"]["part"] == "Ball bearing %s (%s)" % (name, text)
    assert "d %g x D %g x B %g mm" % size in k["bearings"]["dimensions"]                                    # 3.5 mm wide is not 4 mm


def test_what_does_not_fit_together_is_said():
    k, b = lines(_dump(), bearing_card=CARD_50, bearing_card_names=["61810-2Z", "628/6-2Z"])
    todo = next(t for t in b["to_be_specified"] if t.startswith("Ball bearing"))
    assert "card 61810-2Z is 50 x 65 x 7 mm, the model is drawn with 6 x 13 x 3.5" in todo and "second bearing of the motor is 628/6-2Z" in todo
    assert k["bearings"]["part"].startswith("Ball bearing to be specified")
    sealed = dict(CARD_50, d=55, D=72, B=9, seals="contact", catalog=dict(manufacturer="SKF", part_number="61811-2RS1"))
    k, b = lines(_dump(bearing_d=55.0, bearing_D=72.0, bearing_B=9.0), bearing_card=sealed, bearing_card_names=["61811-2RS1"])
    assert k["bearings"]["part"].startswith("Ball bearing 61811-2RS1") and "Fusion design names 61811-2RZ" in k["bearings"]["notes"]


def test_the_parts_list_takes_the_bearing_the_model_is_drawn_with(tmp_path):
    import yaml
    from motor_ai_sim.cad import bom_store, store
    lib = tmp_path / "bearings_library.yaml"
    lib.write_text(yaml.safe_dump({"bearings": {"A1": dict(CARD_50, d=1), "B1": dict(CARD_50, d=2), "CAD": dict(CARD_50, d=3)}}), encoding="utf-8")
    eff = dict(die="D", config="L.yaml", variant="L", dies_dir=str(tmp_path), material_cards={}, materials={}, winding={}, files={},
               bearings={"B": {"card": "B1"}, "A": {"card": "A1"}, "lubrication": "grease"})
    asm = lambda e: bom_store.assemble(e, {"profile": {"motor_id": "x", "materials": {}}}, materials_library=str(tmp_path / "none"), bearings_library=str(lib),
                                       wire_stock=str(tmp_path / "none"))
    assert store.drawn_bearing_cards(eff) == ["A1", "B1"] and asm(eff)["bearing_card"]["d"] == 1             # A is drawn, whatever is written first
    chosen = dict(eff, cad_overrides={store.BEARING_CARD_KEY: "CAD"})
    assert store.drawn_bearing_cards(chosen) == ["CAD"] and asm(chosen)["bearing_card"]["d"] == 3 and asm(chosen)["bearing_card_names"] == ["CAD"]


@pytest.mark.parametrize("d,thread", [(2.5, "M2.5x0.45"), (3.0, "M3x0.5"), (4.0, "M4x0.7"), (5.0, "M5x0.8")])
def test_the_screw_has_the_pitch_of_its_size(d, thread):
    s = lines(_dump(bolt_d=d, screw_shank_d=d))[0]["screws"]                                             # ISO 261 coarse series
    assert "DIN 912 %s (Fusion component)" % thread in s["notes"] and "thread %s (ISO 261)" % thread in s["dimensions"]


def test_the_board_of_the_40_mm_motor_is_not_sold_with_every_other_one():
    k, b = lines()                                                                                         # 30 mm stator, no board drawn
    assert k["board"]["total_mass_g"] is None and k["pins"]["total_mass_g"] is None
    text = str(k["board"]) + str(k["pins"])
    assert not any(s in text for s in ("40.05", "CIANO40", "rev C", "ciano40")) and k["board"]["to_be_specified"] and k["pins"]["to_be_specified"]
    d = _dump()
    d["entries"].append(_entry("Phase_board", 900.0, [-15.0, -15.0, 11.0, 15.0, 15.0, 12.6]))
    own = lines(d)[0]["board"]
    assert "Ø30.0 x 1.6 mm (model)" in own["dimensions"] and own["total_mass_g"] == pytest.approx(900.0 * 4.0 / (764.0 * 1.6), abs=2e-3)
    assert b["totals"]["motor_mass_g"] == pytest.approx(sum(l["total_mass_g"] or 0 for l in b["lines"] if l["in_total"]), abs=0.02)


def test_the_40_mm_motor_keeps_its_board():
    k, _ = lines(_dump(stator_up_r=20.0))
    assert "40.05" in k["board"]["dimensions"] and k["board"]["total_mass_g"] == 4.0 and k["pins"]["part"] == "Phase pin CIANO40-PIN-C rev 7"
    assert k["pins"]["qty"] == 3 and k["pins"]["total_mass_g"] > 0


def _other_coil(d):
    """The model carries a Fusion coil of 9 turns 2 x 0.3; the motor has 6 turns 2 x 0.55."""
    for e in d["entries"]:
        if e["label"] in ("Coil", "Coils"):
            e["volume"] = 9 * 2.0 * 0.3 * 50.0 * e["n_solids"]
    return d, [dict(body="Coil", name="num_wires_per_slot", body_value=9.0, motor_value=6.0), dict(body="Coil", name="wire_height", body_value=0.3, motor_value=0.55)]


def test_a_fusion_coil_of_another_winding_is_not_listed_as_the_coil_of_the_motor():
    d, differ = _other_coil(_dump())
    k, b = lines(d, bodies_differ=differ)
    c, w = k["coils"], k["wire"]
    assert "conductor length 450.0 mm per coil" in c["dimensions"]                                       # the drawn body, not 270 / (2 x 0.55)
    for l in (c, w):
        assert l["notes"].startswith("NOT THE PART OF THIS MOTOR") and "num_wires_per_slot 9 (the motor has 6)" in l["notes"] and l["to_be_specified"]
    assert any(t.startswith("Coil: the Fusion body") for t in b["to_be_specified"]) and any("export the Fusion design again" in t for t in b["warnings"])
    assert not k["stator_lam"]["notes"].startswith("NOT") and not lines()[0]["coils"]["to_be_specified"]


def test_the_build_hands_the_difference_to_the_parts_list(tmp_path, monkeypatch):
    from motor_ai_sim.cad import bom_store
    d, differ = _other_coil(_dump(wire_height=0.55))
    p = tmp_path / "dump.json"
    p.write_text(__import__("json").dumps(d), encoding="utf-8")
    eff = dict(die="D", config="L.yaml", variant="L", dies_dir=str(tmp_path), material_cards=dict(CARDS), materials=dict(stator_core="20SW1200", magnet="F52SH"),
               winding={}, bearings={}, files={})
    none = str(tmp_path / "none")
    info = bom_store.write(str(p), eff, {"profile": {"motor_id": "x", "materials": MATS}}, str(tmp_path / "x"), materials_library=none, bearings_library=none,
                           wire_stock=none, bodies_differ=differ)
    assert any("wire_height 0.3 (the motor has 0.55)" in w for w in info["warnings"])
    assert "NOT THE PART OF THIS MOTOR" in (tmp_path / "x_BOM.csv").read_text(encoding="utf-8-sig")
