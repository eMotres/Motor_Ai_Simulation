"""Invented geometry and program stubs for the section trial adapter."""
from pathlib import Path
import math

import pytest
from shapely.affinity import rotate
from shapely.geometry import Point, box

from motor_ai_sim.cad import solidcraft_section as section


PARAMS = {
    "num_slots": 4, "num_poles": 4, "stator_outer_radius": 5.0,
    "stator_inner_radius": 4.0, "rotor_outer_radius": 3.0,
    "rotor_inner_radius": 1.0, "shaft_inner_radius": 0.4,
}


class Program:
    def __init__(self):
        self.calls = 0

    def read_model(self, model, params=None, cli=None):
        return {"parameters": [{"name": key, "value": value} for key, value in (params or {}).items()],
                "bodies": [{"name": "active_body"}]}

    def version(self, cli=None):
        return "stub-1"

    def probe(self, model, changes, cli=None, *, params=None):
        self.calls += 1
        assert params is not None
        return [{"name": name, "changed": 1, "added": 0, "failed": [], "still": []} for name in changes]


class Backend:
    def __init__(self):
        self.program = Program()
        self.calls = 0

    def __call__(self, model, params, spec, cli):
        self.calls += 1
        poles = int(params["num_poles"])
        slots = int(params["num_slots"])
        disk = lambda r: Point(0, 0).buffer(r, resolution=math.lcm(8, poles, slots))
        mag = rotate(box(2.2, -.12, 2.5, .12), 180 / poles, origin=(0, 0))
        return {"stator": disk(5).difference(disk(4)),
                "rotor": disk(2).difference(disk(1)),
                "magnets": [rotate(mag, i * 360 / poles, origin=(0, 0)) for i in range(poles)],
                "provenance": {"source": "invented"}}


class Motor:
    def __init__(self, params=PARAMS):
        self.parameters = {**params, "motor_length": 8.0}

    def _get_2d_polygons_built(self, angle):
        self._slot_cut_x_mm = 0.2
        self._slot_cut_x_max_mm = 0.4
        self._coils_overflow = False
        self._n_wires_fit = 1
        return {
            "coils": [box(3.6, -.1, 3.8, .1)], "wire_insulation": [],
            "slot_insulation": [], "coils_overflow": False, "n_wires_fit": 1,
            "n_wires_requested": 1, "wire_split": 1, "strip_width_mm": .2,
            "wire_column_mm": .2, "slot_cut_x_mm": .2, "slot_cut_x_max_mm": .4,
            "stator_outer_notches": False,
        }


def spec(values=PARAMS):
    return {"parameter_keys": list(PARAMS), "active_parameter_keys": list(PARAMS),
            "probe_values": {name: str(value * 1.01) for name, value in values.items()},
            "native_stator_to_api_deg": 0.0, "native_rotor_to_api_deg": 0.0,
            "cli_version": "stub-1", "active_body_names": ["active_body"]}


def test_full_contract_periodicity_and_fresh_cache_containers(tmp_path):
    section.clear_cache()
    model = tmp_path / "example.sc"
    model.write_text("invented")
    backend = Backend()
    motor = Motor()
    first = section.build_section(motor, str(model), PARAMS, spec(), backend=backend)
    assert tuple(first) == section._KEYS
    assert [pol for _, pol in first["magnets"]] == [-1, 1, -1, 1]
    assert first["stator"].is_valid and first["in_band"].is_valid
    assert first["stator"].intersection(first["coils"][0]).area == 0
    assert motor._n_wires_fit == 1
    first["magnets"].clear()
    second = section.build_section(Motor(), str(model), PARAMS, spec(), backend=backend)
    assert len(second["magnets"]) == 4
    assert backend.calls == 1 and backend.program.calls == 1
    moved = section.build_section(Motor(), str(model), PARAMS, spec(),
                                  rotor_angle_deg=7, backend=backend)
    assert backend.calls == 1
    assert moved["magnets"][0][0].area == pytest.approx(second["magnets"][0][0].area)
    assert not moved["magnets"][0][0].equals(second["magnets"][0][0])


def test_unknown_dead_and_missing_model_refuse(tmp_path):
    backend = Backend()
    model = tmp_path / "example.sc"
    model.write_text("invented")
    with pytest.raises(section.SectionError, match="unknown"):
        section.build_section(Motor(), str(model), {**PARAMS, "mystery": 1}, spec(), backend=backend)
    with pytest.raises(section.SectionError, match="unknown"):
        section.build_section(Motor(), str(model), {**PARAMS, "dead_key": 1},
                              {**spec(), "parameter_keys": list(PARAMS) + ["dead_key"]}, backend=backend)
    with pytest.raises(section.SectionError, match="missing"):
        section.build_section(Motor(), str(tmp_path / "missing.sc"), PARAMS, spec(), backend=backend)


def test_nonperiodic_model_refuses(tmp_path):
    model = tmp_path / "example.sc"
    model.write_text("invented")
    backend = Backend()
    class Broken(Backend):
        def __call__(self, *args):
            out = super().__call__(*args)
            out["stator"] = out["stator"].difference(box(4.5, -.1, 5.1, .1))
            return out
    with pytest.raises(section.SectionError, match="periodic"):
        section.build_section(Motor(), str(model), PARAMS, spec(), backend=Broken())


def test_fourteen_pole_phase_and_paired_slot_count(tmp_path):
    section.clear_cache()
    model = tmp_path / "example.sc"
    model.write_text("invented")
    values = {**PARAMS, "num_slots": 12, "num_poles": 14}
    result = section.build_section(Motor(values), str(model), values, spec(values), backend=Backend())
    first = result["magnets"][0][0].centroid
    assert len(result["magnets"]) == 14
    assert math.degrees(math.atan2(first.y, first.x)) == pytest.approx(180 / 14, abs=1e-6)
    assert result["magnets"][0][1] == -1


def test_one_and_two_sector_wedges_keep_full_disk():
    disk = Point(0, 0).buffer(2, resolution=64)
    assert section._master_repeat(disk, 1, 4).equals(disk)
    repeated = section._master_repeat(disk, 2, 4)
    assert repeated.symmetric_difference(disk).area < 1e-8


def test_spec_cannot_whitelist_arbitrary_key_or_ignore_active_slot_shape(tmp_path):
    model = tmp_path / "example.sc"
    model.write_text("invented")
    values = {**PARAMS, "made_up": 1}
    permit = {**spec(), "parameter_keys": list(values),
              "active_parameter_keys": list(values), "probe_values": {**spec()["probe_values"], "made_up": 2}}
    with pytest.raises(section.SectionError, match="unknown"):
        section.build_section(Motor(values), str(model), values, permit, backend=Backend())
    values = {**PARAMS, "wire_split": 2}
    permit = {**spec(), "parameter_keys": list(values)}
    with pytest.raises(section.SectionError, match="drawing effect"):
        section.build_section(Motor(values), str(model), values, permit, backend=Backend())


def test_cache_key_includes_normalized_values_and_cli_version(tmp_path):
    section.clear_cache()
    model = tmp_path / "example.sc"
    model.write_text("invented")
    backend = Backend()
    section.build_section(Motor(), str(model), PARAMS, spec(), backend=backend)
    other = Motor()
    other.parameters["motor_length"] = 9.0
    section.build_section(other, str(model), PARAMS, spec(), backend=backend)
    assert backend.calls == 2
    backend.program.version = lambda cli=None: "stub-2"
    with pytest.raises(section.SectionError, match="version"):
        section.build_section(Motor(), str(model), PARAMS, spec(), backend=backend)


def test_known_legacy_key_requires_explicit_ignored_declaration(tmp_path):
    model = tmp_path / "example.sc"
    model.write_text("invented")
    values = {**PARAMS, "slot_hs": .1}
    permit = {**spec(), "parameter_keys": list(values)}
    with pytest.raises(section.SectionError, match="unknown"):
        section.build_section(Motor(values), str(model), values, permit, backend=Backend())
    permit["ignored_parameter_keys"] = ["slot_hs"]
    result = section.build_section(Motor(values), str(model), values, permit, backend=Backend())
    assert result["stator"].is_valid


def test_parameter_that_only_changes_other_bodies_refuses(tmp_path):
    model = tmp_path / "example.sc"
    model.write_text("invented")
    backend = Backend()
    backend.program.probe = lambda model, changes, **kwargs: [
        {"name": name, "changed": 1, "added": 0, "failed": [], "still": ["active_body"]}
        for name in changes]
    with pytest.raises(section.SectionError, match="active section body"):
        section.build_section(Motor(), model, PARAMS, spec(), backend=backend)


def test_pinned_count_must_agree_everywhere(tmp_path):
    section.clear_cache()
    model = tmp_path / "example.sc"
    model.write_text("invented")
    values = {**PARAMS, "num_seg": 2}
    permit = {**spec(), "parameter_keys": list(values), "pinned_parameters": {"num_seg": 2}}

    class Counted(Backend):
        def __init__(self, drawn):
            super().__init__()
            read = self.program.read_model
            self.program.read_model = lambda *a, **k: (lambda g: {**g, "parameters": g["parameters"] + [
                {"name": "num_seg", "value": drawn}]})(read(*a, **k))

    # the count is not probed: no change of it alone gives a motor
    asked = []
    backend = Counted(2)
    probe = backend.program.probe
    backend.program.probe = lambda model, changes, **k: asked.extend(changes) or probe(model, changes, **k)
    assert section.build_section(Motor(values), str(model), values, permit, backend=backend)["stator"].is_valid
    assert "num_seg" not in asked and "num_slots" in asked
    # another count in the model, in the configuration or in the spec is refused
    section.clear_cache()
    with pytest.raises(section.SectionError, match="pinned parameter num_seg"):
        section.build_section(Motor(values), str(model), values, permit, backend=Counted(3))
    other = {**values, "num_seg": 1}
    with pytest.raises(section.SectionError, match="pinned parameter num_seg"):
        section.build_section(Motor(other), str(model), other, permit, backend=Counted(2))
    with pytest.raises(section.SectionError, match="pinned parameter num_seg"):
        section.build_section(Motor(values), str(model), values, {**permit, "pinned_parameters": {"num_seg": 1}}, backend=Counted(2))
    # a key cannot be proved and pinned at once, and without the pin it is still refused
    with pytest.raises(section.SectionError, match="neither active nor ignored"):
        section.build_section(Motor(values), str(model), values, {**permit, "pinned_parameters": {"num_slots": 4}}, backend=Counted(2))
    with pytest.raises(section.SectionError, match="drawing effect"):
        section.build_section(Motor(values), str(model), values, {**permit, "pinned_parameters": {}}, backend=Counted(2))


class Pocketed(Backend):
    """Magnets with round lower corners in sharp pockets of the rotor, cut in two independent roundings."""

    def __call__(self, model, params, spec, cli):
        out = super().__call__(model, params, spec, cli)
        poles = int(params["num_poles"])
        ring = Point(0, 0).buffer(3, resolution=64 * poles).difference(Point(0, 0).buffer(1, resolution=64 * poles))
        sharp = box(1.5, -.3, 2.8, .3)
        round_ = box(1.55, -.25, 2.75, .25).buffer(.05, resolution=24)
        turn = lambda g, i: rotate(g, (2 * i + 1) * 180 / poles, origin=(0, 0))
        for i in range(poles):
            ring = ring.difference(turn(sharp, i))
        out["rotor"] = ring
        out["magnets"] = [turn(rotate(rotate(round_, 17, origin=(0, 0)), -17, origin=(0, 0)), i) for i in range(poles)]
        return out


def test_pocket_and_magnet_share_vertices_and_keep_their_areas(tmp_path):
    section.clear_cache()
    model = tmp_path / "example.sc"
    model.write_text("invented")
    backend = Pocketed()
    result = section.build_section(Motor(), str(model), PARAMS, spec(), backend=backend)
    source = backend(str(model), {k: str(v) for k, v in PARAMS.items()}, {}, None)
    rotor, magnets = result["rotor"], [g for g, _ in result["magnets"]]
    # one material per point: no sliver between the two, in any pole
    assert rotor.intersection(magnets[0].union(magnets[1])).area == 0
    corners = {p for ring in [rotor.exterior, *rotor.interiors] for p in ring.coords}
    for magnet in magnets:
        touching = [p for p in magnet.exterior.coords if rotor.boundary.distance(Point(p)) < 1e-6]
        assert len(touching) >= 8 and set(touching) <= corners
        # what does not touch stands off by more than the weld tolerance
        off = [rotor.boundary.distance(Point(p)) for p in magnet.exterior.coords if p not in touching]
        assert min(off) >= 2 * PARAMS["stator_outer_radius"] / 4000
    # the areas are those of the model
    assert rotor.area == pytest.approx(source["rotor"].area, rel=1e-6)
    assert result["stator"].area == pytest.approx(source["stator"].area, rel=1e-6)
    assert sum(g.area for g in magnets) == pytest.approx(sum(g.area for g in source["magnets"]), rel=1e-3)
    # the air of the rounded corners is still there
    assert result["in_band"].area > math.pi * (result["mid_r_mm"] ** 2 - 9) * .99


def test_only_the_first_run_of_a_version_pays_for_the_probes(tmp_path):
    model = tmp_path / "v0001.sc"
    model.write_text("invented")

    def run(permit=None, values=PARAMS, backend=None):
        section.clear_cache()                                   # as in a new process
        backend = backend or Backend()
        section.build_section(Motor(values), str(model), values, permit or spec(), backend=backend)
        return backend.program.calls

    assert run() == 1 and run() == 0
    assert run(values={**PARAMS, "shaft_inner_radius": 0.41}) == 0    # another value, the same proof
    # another version of the model, other probes or other bodies are proved again
    assert run({**spec(), "probe_values": {**spec()["probe_values"], "num_poles": "6"}}) == 1
    model.write_text("changed")
    assert run() == 1 and run() == 0
    # a damaged file proves nothing
    section._proof_file(model).write_text("{")
    assert run() == 1


def test_a_failed_probe_is_never_kept(tmp_path):
    section.clear_cache()
    model = tmp_path / "v0001.sc"
    model.write_text("invented")
    backend = Backend()
    backend.program.probe = lambda model, changes, **k: [
        {"name": name, "changed": 0, "added": 0, "failed": [], "still": ["active_body"]} for name in changes]
    with pytest.raises(section.SectionError, match="did not change"):
        section.build_section(Motor(), str(model), PARAMS, spec(), backend=backend)
    assert not section._proof_file(model).exists()


def test_pocket_clearance_is_taken_only_when_it_drives_the_model(tmp_path):
    section.clear_cache()
    model = tmp_path / "example.sc"
    model.write_text("invented")
    values = {**PARAMS, "magnet_pocket_clearance": .035}
    active = {**spec(values), "parameter_keys": list(values), "active_parameter_keys": list(values)}
    seen = {}

    class Seen(Backend):
        def __call__(self, model, params, spec, cli):
            seen.update(params)
            return super().__call__(model, params, spec, cli)

    assert section.build_section(Motor(values), str(model), values, active, backend=Seen())["rotor"].is_valid
    assert seen["magnet_pocket_clearance"] == "0.035"
    with pytest.raises(section.SectionError, match="does not reach the model|drawing effect"):
        section.build_section(Motor(values), str(model), values, {**spec(), "parameter_keys": list(values)}, backend=Seen())
