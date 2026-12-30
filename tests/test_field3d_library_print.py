"""Which cards of the library a 3-D run was calculated with, and which of them say something else today.

The library of these tests is a copy of the one in the repository that a test may change; no field is solved."""
from __future__ import annotations

import copy
import dataclasses
import json

import numpy as np
import pytest
import yaml

from motor_ai_sim import bearings, materials
from motor_ai_sim.field3d import library_print as LP
from test_config_visibility import DIE, DUTY, PUB, client, env  # noqa: F401
from test_field3d_points import _catalogue, _form, _run

STEEL, MAGNET, BEARING = "20SW1200", "N52UH", "6209-2Z"
ASSIGNED = {"stator_core": STEEL, "rotor_core": STEEL, "magnet": MAGNET, "slot": "copper", "slot_insulation": "polyimide"}
ENDS = {"A": {"card": BEARING}, "B": {"card": BEARING, "lubricant": "LGMT_2"}}


@pytest.fixture
def library(monkeypatch, tmp_path):
    """Change a card with ``library(path in the file, value)``; ``library()`` gives the content."""
    files, content = {}, {}
    for module, name in ((materials, "materials_library.yaml"), (bearings, "bearings_library.yaml")):
        content[name] = yaml.safe_load(module._DEFAULT_LIB_PATH.read_text(encoding="utf-8"))
        files[name] = tmp_path / name

    def write(name):
        files[name].write_text(yaml.safe_dump(content[name], allow_unicode=True), encoding="utf-8")
        for module in (materials, bearings):
            monkeypatch.setattr(module, "_library", None)
            monkeypatch.setattr(module, "_lib_checked", 0.0)

    for module, name in ((materials, "materials_library.yaml"), (bearings, "bearings_library.yaml")):
        monkeypatch.setattr(module, "_LIB_PATH", files[name])
        write(name)

    def change(*path, value=None, drop=False):
        name = "bearings_library.yaml" if path and path[0] in ("bearings", "lubricants") else "materials_library.yaml"
        if path:
            at = content[name]
            for key in path[:-1]:
                at = at[key]
            if drop:
                del at[path[-1]]
            else:
                at[path[-1]] = value
            write(name)
        return content[name]

    yield change
    monkeypatch.undo()
    materials.reload()
    bearings._library, bearings._lib_checked = None, 0.0


def spec(coupled=True, assigned=None, own=None, ends=ENDS):
    return {"materials": {"assignment": assigned or ASSIGNED, "materials": own or {}},
            "settings": {"solve_type": "coupled", "coupled": {"bearings": {"assignment": ends, "named": True}}} if coupled else {"solve_type": "period"}}


names = lambda block: [(c["part"], c["name"]) for c in block["cards"]]                                                       # noqa: E731


@pytest.mark.parametrize("kind", sorted(LP.GROUPS))
def test_every_field_of_a_card_moves_a_result_or_is_said_not_to(kind):
    """A new field of a card class has to be put on one of the two sides."""
    module = bearings if kind in ("BearingCard", "Lubricant") else materials
    grouped = [f for fields in LP.GROUPS[kind].values() for f in fields]
    assert len(set(grouped)) == len(grouped) and not set(grouped) & set(LP.SILENT[kind])
    assert set(grouped) | set(LP.SILENT[kind]) == {f.name for f in dataclasses.fields(getattr(module, kind))}


def test_a_run_names_the_cards_its_solver_reads(library):
    block = LP.used(spec())
    assert names(block) == sorted([(LP.BEARING, BEARING), (LP.LUBRICANT, "LGMT_2"), (LP.LUBRICANT, bearings.get_bearing(BEARING).default_lubricant),
                                   ("magnet", MAGNET), ("rotor_core", STEEL), ("slot", "copper"), ("slot_insulation", "polyimide"), ("stator_core", STEEL)])
    assert block["version"] == LP.VERSION and set(block["files"]) >= {"materials", "bearings"} and LP.clean(block) == block
    # a field at given temperatures reads the magnetic parts and the wire, no insulation and no bearing
    assert names(LP.used(spec(coupled=False))) == [("magnet", MAGNET), ("rotor_core", STEEL), ("slot", "copper"), ("stator_core", STEEL)]
    # a card the user brought is not one of the library, even under the name of one
    assert ("magnet", MAGNET) not in names(LP.used(spec(own={MAGNET: {"category": "magnet", "Br": 1.0}})))
    assert names(LP.used(spec(ends=None))) == [c for c in names(block) if c[0] not in (LP.BEARING, LP.LUBRICANT)]
    assert json.loads(json.dumps(block)) == block and "1.43" not in json.dumps(block)                                         # prints, no values


def test_the_same_library_changes_nothing(library):
    block = LP.used(spec())
    assert LP.changed(block) == []
    library("magnet", MAGNET, "description", value="other words")
    library("magnet", MAGNET, "density", value=7000)
    library("magnet", MAGNET, "sigma", value="7.692308e5")                                                                     # another way to write the same number
    library("steel", STEEL, "yield_strength_mpa", value=1.0)
    library("bearings", BEARING, "n_limit_grease_rpm", value=1.0)
    assert LP.changed(block) == [] and LP.used(spec())["files"] != block["files"]


def test_a_changed_card_is_named_with_what_changed(library):
    block = LP.used(spec())
    curve = copy.deepcopy(library()["magnet"][MAGNET]["bh_curve"])
    curve[3][1] += 0.01
    library("magnet", MAGNET, "bh_curve", value=curve)
    library("magnet", MAGNET, "sigma", value=555555.6)
    library("conductor", "copper", "thermal_conductivity", value=1.0)
    library("lubricants", "LGMT_2", "nu40", value=1.0)
    assert LP.changed(block) == [{"part": LP.LUBRICANT, "card": "LGMT_2", "what": ["viscosity"]}, {"part": "magnet", "card": MAGNET, "what": ["curve", "conductivity"]},
                                 {"part": "slot", "card": "copper", "what": ["heat"]}]


def test_a_card_that_is_gone_is_said_to_be_gone(library):
    assigned = {**ASSIGNED, "stator_core": "Synthetic Steel"}
    library("steel", "Synthetic Steel", value=copy.deepcopy(library()["steel"][STEEL]))
    block = LP.used(spec(assigned=assigned))
    assert LP.changed(block) == []
    library("steel", "Synthetic Steel", drop=True)
    assert LP.changed(block) == [{"part": "stator_core", "card": "Synthetic Steel", "what": [LP.GONE]}]


def test_nothing_is_claimed_about_a_result_that_does_not_say():
    assert LP.changed(None) == LP.changed({}) == LP.changed({"version": LP.VERSION + 1, "cards": [{"part": "magnet", "name": "none", "prints": {}}]}) == []


@pytest.mark.parametrize("broken", [[], {}, {"version": 1}, {"version": "x", "cards": []}, {"version": 1, "cards": [{"part": "magnet"}]},
                                    {"version": 1, "cards": [{"part": "magnet", "name": "M", "prints": {"curve": "1.43 T"}}]}, {"version": 1, "cards": [], "files": {"materials": "C:/x"}},
                                    {"version": 1, "cards": [{"part": "magnet", "name": "M", "prints": {}}] * 33}])
def test_a_broken_block_does_not_go_into_the_store(broken):
    with pytest.raises(ValueError):
        LP.clean(broken)


def test_a_stored_result_keeps_the_block_and_shows_the_cards_that_changed(library, monkeypatch, tmp_path):
    from motor_ai_sim.field3d import point_results as p
    monkeypatch.setattr(p, "_path", lambda: tmp_path / "field3d_points.json")
    die, cfg, _duty = _catalogue()
    assert _form()["library"] is None                                                                                          # a run from before
    p.put("Synthetic Die", "Config A", "rated", _form({**_run(), "library": LP.used(spec())}))
    shown = lambda: p.view("Synthetic Die", "Config A", die, cfg)[0]                                                          # noqa: E731
    assert shown()["other_cards"] == [] and "library" not in shown()
    library("magnet", MAGNET, "Br", value=1.0)
    assert shown()["other_cards"] == [{"part": "magnet", "card": MAGNET, "what": ["remanence"]}] and shown()["outdated"] == []
    library("magnet", MAGNET, "beta_hcj_pct_per_k", value=-0.6)
    assert shown()["other_cards"] == [{"part": "magnet", "card": MAGNET, "what": ["remanence", "temperature"]}]
    with pytest.raises(ValueError):
        _form({**_run(), "library": {"version": 1}})


def test_the_process_writes_the_block_and_a_mesh_alone_has_none(library, monkeypatch, tmp_path):
    from motor_ai_sim.field3d import child, engine
    from motor_ai_sim.field3d.run_format import MESH_ONLY
    from test_field3d import REGIONS

    def write(spec_, out, *_):
        out.mesh_prism([[0, 1, 0], [0, 0, 1]], [[0], [1], [2]], [0, 1], [[1]], REGIONS, {})
        out.state(0.0, B=np.zeros((3, 1)))
    monkeypatch.setattr(engine, "solve", write)
    given = {"head": {"solve_type": "period"}, "inputs": {"connection": "2S"}, "override": {}, "geometry": {}, **spec(coupled=False)}
    (tmp_path / "spec.json").write_text(json.dumps(given), encoding="utf-8")
    assert child.main(tmp_path) == 0
    assert json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))["library"] == LP.used(spec(coupled=False))
    alone = tmp_path / "alone"
    alone.mkdir()
    (alone / "spec.json").write_text(json.dumps({**given, "head": {"solve_type": "period", "machine": {}}, "only": MESH_ONLY}), encoding="utf-8")
    seen = []
    monkeypatch.setattr(engine, "mesh_only", lambda spec_, out: seen.append(dict(out.doc)) or (_ for _ in ()).throw(RuntimeError("enough")))
    assert child.main(alone) != 0
    assert seen and "library" not in seen[0]


def test_an_own_run_is_outdated_by_a_changed_card(library):
    from types import SimpleNamespace
    from motor_ai_sim.routes import field3d as route
    doc = {"inputs": {"current_A_rms": 10.0}, "geometry": {}, "solve_type": "period", "library": LP.used(spec(coupled=False))}
    plan = {"inputs": {"current_A_rms": 10.0}, "geometry": {}}
    keys = lambda: [c["key"] for c in route._outdated(SimpleNamespace(doc=doc), plan)]                                        # noqa: E731
    assert keys() == []
    library("magnet", MAGNET, "sigma", value=1.0)
    assert keys() == ["own_cards"]
    doc.pop("library")
    assert keys() == []
