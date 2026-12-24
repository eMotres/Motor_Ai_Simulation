"""The machine a sweep, a chart and a cached point belong to includes the winding's layers, layout and phase sets and the
state of the parts.

The solve reads all of them from the loaded machine.  The fingerprint held the connection only: after a change from one coil side
per slot to two, or of a part from "included" to "excluded" (solved as air), the same sweep was answered from the points of the
machine before the change and its chart still passed as this machine's.
"""
from __future__ import annotations

import copy

import pytest

from motor_ai_sim.config import get_config
from motor_ai_sim.routes import optimization as O
from motor_ai_sim.simulation.geometry_2d import build_winding_layout


@pytest.fixture
def fp(monkeypatch):
    """``fp(winding=…, parts=…)``: the fingerprint of the test machine with these blocks changed."""
    base = copy.deepcopy(dict(get_config()))
    base["winding"] = {k: v for k, v in dict(base.get("winding") or {}).items()
                       if k not in ("layers", "layout", "phases", "set1_paths", "set_neutrals")}
    base.pop("parts", None)

    def ask(winding=None, parts=None):
        cfg = copy.deepcopy(base)
        cfg["winding"].update(winding or {})
        if parts is not None:
            cfg["parts"] = parts
        monkeypatch.setattr(O, "get_config", lambda *a, **k: cfg)
        monkeypatch.setattr("motor_ai_sim.config.get_config", lambda *a, **k: cfg)
        got = O._config_fingerprint()
        assert got != "nofp"
        return got
    ask.geometry = base["geometry"]
    return ask


def _layout(geometry, single=True):
    slots = int(geometry.get("num_slots") or geometry["num_seg"] * geometry["num_slots_per_segment"])
    poles = int(geometry.get("num_poles") or geometry["num_seg"] * geometry["num_poles_per_segment"])
    return ["%s" % (p if d > 0 else p.lower()) for p, d in build_winding_layout(slots, poles // 2, single_layer=single)]


def test_an_ordinary_machine_keeps_the_print_its_stored_sweeps_carry(fp):
    auto = "|".join(_layout(fp.geometry))
    plain = fp()
    assert fp(winding={"layers": 1, "layout": "", "phases": 3, "set1_paths": "", "set_neutrals": "isolated"}) == plain
    assert fp(winding={"layout": auto}) == plain                       # an explicit copy of the automatic winding
    assert fp(parts={"magnet": "included", "shaft": "excluded"}) == plain   # the shaft always takes part (owner rule)


def test_another_winding_is_another_machine(fp):
    swapped = _layout(fp.geometry)
    swapped = [{"A": "B", "a": "b", "B": "A", "b": "a"}.get(x, x) for x in swapped]      # phases A and B exchanged
    prints = [fp(), fp(winding={"layers": 2}), fp(winding={"layout": "|".join(swapped)}),
              fp(winding={"phases": 6, "set1_paths": "1,2"}), fp(winding={"phases": 6, "set1_paths": "1,3"}),
              fp(winding={"phases": 6, "set1_paths": "1,2", "set_neutrals": "common"})]
    assert len(set(prints)) == len(prints)


def test_another_part_state_is_another_machine(fp):
    prints = [fp(), fp(parts={"rotor_core": "reference"}), fp(parts={"rotor_core": "excluded"}),
              fp(parts={"sleeve": "excluded"})]
    assert len(set(prints)) == len(prints)
