"""Strict trial adapter for a SolidCraft mid-plane motor section."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path


class SectionError(RuntimeError):
    """The selected model cannot supply this calculation section."""


SolidCraftSectionError = SectionError


class SolidCraftSection:
    """A model-backed section producer with the current builder's public contract."""

    def __init__(self, model, parameters, spec, *, cli=None):
        from copy import deepcopy
        from motor_ai_sim.cadquery_geometry import CadQueryMotor
        self._model, self._cli = model, cli
        self._values, self._spec = deepcopy(dict(parameters)), deepcopy(dict(spec))
        self._builder = CadQueryMotor()
        self._builder.set_parameters(self._values)

    def get_2d_polygons(self, rotor_angle_deg=0.0):
        result = build_section(self._builder, self._model, self._values, self._spec,
                               rotor_angle_deg=rotor_angle_deg, cli=self._cli)
        for name in _ATTRS:
            setattr(self, name, getattr(self._builder, name))
        return result


_LOCK = threading.RLock()
_CACHE = OrderedDict()
_ATTRS = ("_slot_cut_x_mm", "_slot_cut_x_max_mm", "_coils_overflow", "_n_wires_fit")
_KEYS = ("stator", "magnets", "rotor", "shaft", "sleeve", "sleeve_r_mm",
         "air_gap", "in_band", "out_band", "mid_r_mm", "r_outer_boundary_mm",
         "coils", "wire_insulation", "slot_insulation", "coils_overflow",
         "n_wires_fit", "n_wires_requested", "wire_split", "strip_width_mm",
         "wire_column_mm", "slot_cut_x_mm", "slot_cut_x_max_mm", "stator_outer_notches")
_ANCILLARY = {"wire_height", "wire_spacing_y",
              "num_wires_per_slot", "wire_omit", "wire_bore_margin",
              "omit_wires", "outer_air_factor", "k_end_by_turns",
              "sleeve_thickness", "shaft_height"}
_IGNORABLE = {"slot_hs", "wire_parallel", "magnet_top", "shaft_diameter", "magnet_lamination"}


def _fresh(result):
    return {key: list(value) if isinstance(value, list) else value
            for key, value in result.items()}


def _ring(inner, outer, count):
    from motor_ai_sim.cadquery_geometry import _circle_points
    from shapely.geometry import Polygon
    return Polygon(_circle_points(outer, count),
                   [_circle_points(inner, count)] if inner else None)


def _master_repeat(geom, count, radius):
    from shapely.affinity import rotate
    from shapely.geometry import Polygon
    from shapely import remove_repeated_points, unary_union
    if count == 1:
        if geom.is_empty or not geom.is_valid:
            raise SectionError("model master region is empty or invalid")
        return geom
    half = math.pi / count
    edge = [(radius * math.cos(math.pi / 2 + sign * half),
             radius * math.sin(math.pi / 2 + sign * half)) for sign in (-1, 1)]
    # For a 180-degree master, the straight chord between radial tips
    # misses the upper half-disk. An intermediate outer point spans it.
    arc = [(radius * math.cos(math.pi / 2), radius * math.sin(math.pi / 2))] if count == 2 else []
    wedge = Polygon([(0, 0), edge[0]] + arc + [edge[1]])
    master = geom.intersection(wedge)
    if master.is_empty or not master.is_valid:
        raise SectionError("model master sector is empty or invalid")
    repeated = unary_union([rotate(master, i * 360 / count, origin=(0, 0))
                            for i in range(count)], grid_size=max(1e-10, radius * 2.5e-12))
    # The seams between the copies leave point pairs at rounding distance.
    repeated = remove_repeated_points(repeated, radius * 1e-9)
    if repeated.is_empty or not repeated.is_valid:
        raise SectionError("repeated model sectors are invalid")
    if repeated.symmetric_difference(geom).area > max(1e-8, geom.area * 1e-7):
        raise SectionError("model section is not periodic at configured count")
    return repeated


def _shape(geom, name):
    if geom is None or geom.is_empty or not geom.is_valid or geom.area <= 0:
        raise SectionError("SolidCraft section has no valid %s region" % name)


def _open_needles(magnet, rotor, scale_mm):
    """A round magnet corner in a sharp pocket leaves an air wedge that closes to nothing. Drop the magnet's vertices
    that stand off the pocket by less than the builder's own weld tolerance: the wedge then opens at a finite angle."""
    from motor_ai_sim.cadquery_geometry import _WELD_DIV
    from shapely.geometry import Point, Polygon
    tol, line = scale_mm / _WELD_DIV, rotor.boundary
    if magnet.geom_type != "Polygon" or magnet.interiors:
        raise SectionError("a magnet section must be one ring without holes")
    ring = list(magnet.exterior.coords)[:-1]
    kept = [q for q in ring if not 1e-6 < line.distance(Point(q)) < tol]
    result = Polygon(kept) if len(kept) > 3 else None
    if result is None or not result.is_valid or result.symmetric_difference(magnet).area > magnet.area * 1e-3:
        raise SectionError("magnet corner wedges could not be opened")
    return result


def _proof_file(model):
    path = Path(model)
    return path.with_name(path.name + ".probes.json")


def _proved(model, proof):
    """True when these very probes passed on this version of the model with this program: whether a parameter reaches the
    iron belongs to the model, so only the first run pays for it. The value asked for is checked in every run."""
    path = _proof_file(model)
    try:
        return not path.is_symlink() and json.loads(path.read_text(encoding="utf-8")) == proof
    except (OSError, ValueError):
        return False


def _keep_proof(model, proof):
    """Beside the model, whole or not at all; a folder that cannot be written only costs the next run its time."""
    path, written = _proof_file(model), None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=path.name, suffix=".tmp",
                                         delete=False) as fh:
            written = Path(fh.name)
            json.dump(proof, fh, sort_keys=True)
        os.replace(written, path)
    except OSError:
        if written:
            written.unlink(missing_ok=True)


def _params(model, values, normalized, spec, cli, program, digest=None, actual_version=None):
    from motor_ai_sim.geometry.motor_geometry import ALL_DERIVED_GEOMETRY_NAMES
    from motor_ai_sim.geo_fingerprint import BASELINE_KEYS, POST_BASELINE_KEYS, KNOWN_POST_BASELINE
    from .solidcraft_check import _number, _same
    accepted, active = spec.get("parameter_keys"), spec.get("active_parameter_keys")
    if not isinstance(accepted, (list, tuple, set)) or not isinstance(active, (list, tuple, set)):
        raise SectionError("spec needs explicit parameter_keys and active_parameter_keys")
    ignored = spec.get("ignored_parameter_keys", ())
    if not isinstance(ignored, (list, tuple, set)) or set(ignored) - _IGNORABLE:
        raise SectionError("ignored_parameter_keys may name only known unused or electrical keys")
    canonical = (set(BASELINE_KEYS) | set(POST_BASELINE_KEYS) | set(KNOWN_POST_BASELINE)
                 | set(ALL_DERIVED_GEOMETRY_NAMES)
                 | {"shaft_inner_radius", "outer_air_factor", "omit_wires", "magnet_lamination_tan"})
    unknown = set(values) - canonical - set(ignored)
    unknown |= set(active) - canonical
    unknown |= set(values) - set(accepted)
    unknown |= (set(values) & _IGNORABLE) - set(ignored)
    if unknown:
        raise SectionError("unknown section parameter(s): %s" % ", ".join(sorted(unknown)))
    if set(active) - set(accepted):
        raise SectionError("active keys are outside parameter_keys")
    if set(active) & set(ignored):
        raise SectionError("an ignored key cannot also drive the model")
    # Counts that no single change can probe (a segment count moves only together with its slots and poles) are pinned:
    # the configuration must ask for exactly the value the model has, anything else is refused.
    pinned = spec.get("pinned_parameters", {})
    if not isinstance(pinned, Mapping) or set(pinned) & (set(active) | set(ignored)):
        raise SectionError("pinned_parameters must be a mapping of keys that are neither active nor ignored")
    derived = set(ALL_DERIVED_GEOMETRY_NAMES) | {"slot_width", "angle_slot", "angle_pole"}
    undriven = set(values) - set(active) - _ANCILLARY - derived - set(ignored) - set(pinned)
    if undriven:
        raise SectionError("parameter(s) have no proved drawing effect: %s" % ", ".join(sorted(undriven)))
    if "parameter_bindings" in spec:
        raise SectionError("parameter_bindings are unsupported; use application key names")
    if float(normalized.get("magnet_lamination_tan", 0) or 0) != 0:
        raise SectionError("in-plane magnet segmentation needs a reviewed pole-piece ordering recipe")
    clearance = float(normalized.get("magnet_pocket_clearance", 0) or 0)
    if clearance and "magnet_pocket_clearance" not in active:
        raise SectionError("the pocket clearance of the configuration does not reach the model")
    if set(active) - set(normalized):
        raise SectionError("active model parameters are missing from the resolved configuration")
    try:
        graph = program.read_model(model, params={key: str(normalized[key]) for key in active}, cli=cli)
    except Exception as exc:
        raise SectionError("SolidCraft model graph could not be read: %s" % exc) from exc
    rows = graph.get("parameters", {})
    if not isinstance(rows, list):
        raise SectionError("model parameter values were not returned for verification")
    returned = {row.get("name"): row for row in rows
                if isinstance(row, Mapping) and not row.get("model")}
    names = set(returned)
    body_names = {row.get("name") for row in graph.get("bodies", [])}
    active_bodies = spec.get("active_body_names")
    if (not isinstance(active_bodies, list) or not active_bodies
            or not set(active_bodies).issubset(body_names)):
        raise SectionError("spec must pin active model body names for parameter probes")
    for key, fixed in pinned.items():
        wanted, got = _number(normalized.get(key)), _number((returned.get(key) or {}).get("value"))
        if wanted is None or got is None or not _same(wanted, got) or not _same(wanted, _number(fixed)):
            raise SectionError("pinned parameter %s differs between configuration, model and spec" % key)
    mapped = {}
    for key in active:
        if key in normalized:
            name = key
            if name not in names:
                raise SectionError("model has no bound parameter %s for %s" % (name, key))
            wanted, got = _number(normalized[key]), _number(returned[name].get("value"))
            if returned[name].get("error") or wanted is None or got is None or not _same(wanted, got):
                raise SectionError("model parameter %s did not take the requested application value" % name)
            mapped[name] = str(normalized[key])
    if not mapped:
        raise SectionError("no active geometry parameter was supplied")
    probe_values = spec.get("probe_values")
    if not isinstance(probe_values, Mapping) or set(mapped) - set(probe_values):
        raise SectionError("spec needs independent probe_values for each bound active parameter")
    changes = {name: str(probe_values[name]) for name in mapped}
    proof = {"model_sha256": digest, "program": actual_version, "active_body_names": sorted(active_bodies),
             "probe_values": changes}
    if digest and _proved(model, proof):
        return mapped
    try:
        observations = program.probe(model, changes, cli=cli, params=mapped)
    except Exception as exc:
        raise SectionError("SolidCraft parameter probe failed: %s" % exc) from exc
    found = {row.get("name"): row for row in observations}
    for name in mapped:
        row = found.get(name)
        if not row or row.get("refused") or row.get("failed") or not (row.get("changed", 0) or row.get("added", 0)):
            raise SectionError("model parameter %s did not change a valid body" % name)
        if "still" not in row or set(active_bodies).issubset(row["still"]):
            raise SectionError("model parameter %s did not change an active section body" % name)
    if digest:
        _keep_proof(model, proof)
    return mapped


def _build(motor, model, values, spec, angle, backend, cli, actual_version, digest=None):
    from shapely.affinity import rotate
    from shapely.ops import unary_union
    from . import solidcraft as program
    from .solidcraft_section_step import section_from_step
    from .solidcraft_section_topology import conform, shaft_from_bore, check_sleeve_contact

    p = motor.parameters
    try:
        slots, poles = int(p["num_slots"]), int(p["num_poles"])
        outer_r, inner_r = float(p["stator_outer_radius"]), float(p["stator_inner_radius"])
        rotor_or, rotor_ir = float(p["rotor_outer_radius"]), float(p["rotor_inner_radius"])
        shaft_ir = float(p["shaft_inner_radius"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SectionError("configuration lacks section radii or slot/pole counts") from exc
    if slots < 2 or poles < 2 or poles % 2:
        raise SectionError("section requires two or more slots and even pole count")
    cad_program = getattr(backend, "program", program)
    if "cli_version" not in spec or actual_version != spec["cli_version"]:
        raise SectionError("SolidCraft CLI version differs from pinned section spec")
    mapped = _params(model, values, p, spec, cli, cad_program, digest, actual_version)
    if "motor_length" not in p:
        raise SectionError("configuration has no motor_length")
    mapped["motor_length"] = str(p["motor_length"])
    if not all(name in spec for name in ("native_stator_to_api_deg", "native_rotor_to_api_deg")):
        raise SectionError("spec must pin native stator and rotor phase transforms")
    try:
        cut_spec = {**spec, "sampling_period_count": math.lcm(slots // 2, poles),
                    "scale_mm": 2 * outer_r}
        native = (backend or section_from_step)(model, mapped, cut_spec, cli)
    except Exception as exc:
        raise SectionError("SolidCraft section extraction failed: %s" % exc) from exc
    if not isinstance(native, Mapping):
        raise SectionError("extractor returned no region mapping")
    for name in ("stator", "rotor"):
        _shape(native.get(name), name)
    source_magnets = native.get("magnets")
    if not isinstance(source_magnets, list) or len(source_magnets) != poles:
        raise SectionError("model must provide one magnet per pole")
    for mag in source_magnets:
        _shape(mag, "magnet")
    radius = 4 * max(outer_r, rotor_or)
    source_stator = rotate(native["stator"], float(spec["native_stator_to_api_deg"]), origin=(0, 0))
    source_rotor = rotate(native["rotor"], float(spec["native_rotor_to_api_deg"]), origin=(0, 0))
    source_magnets = [rotate(m, float(spec["native_rotor_to_api_deg"]), origin=(0, 0))
                      for m in source_magnets]
    if slots % 2:
        raise SectionError("paired-slot stator needs an even slot count")
    stator = _master_repeat(source_stator, slots // 2, radius)
    rotor = _master_repeat(source_rotor, poles, radius)
    # CadQuery's first magnet centre is half a pole pitch above +X.
    target = math.pi / poles
    distance = lambda g: abs(math.atan2(math.sin(math.atan2(g.centroid.y, g.centroid.x) - target),
                                         math.cos(math.atan2(g.centroid.y, g.centroid.x) - target)))
    mag0 = min(source_magnets, key=distance)
    if distance(mag0) > 1e-7:
        raise SectionError("magnet phase differs from the +Y d-axis convention")
    magnets = [rotate(mag0, i * 360 / poles, origin=(0, 0)) for i in range(poles)]
    if unary_union(magnets).symmetric_difference(unary_union(source_magnets)).area > max(1e-8, mag0.area * poles * 1e-7):
        raise SectionError("model magnets are not one-pole periodic")
    mag0 = _open_needles(mag0, rotor, 2 * outer_r)
    magnets = [rotate(mag0, i * 360 / poles, origin=(0, 0)) for i in range(poles)]
    if rotor.intersection(unary_union(magnets)).area > 1e-8:
        raise SectionError("model rotor overlaps a magnet")
    # With no clearance the pocket and the magnet are ONE line cut twice: give both the same vertices, or rounding
    # (1e-10 mm) leaves slivers that belong to two materials.
    from shapely import snap
    snapped = snap(rotor, unary_union(magnets), 1e-9 * outer_r * 50)
    if not snapped.is_valid or snapped.symmetric_difference(rotor).area > 1e-8 * outer_r:
        raise SectionError("rotor pocket could not take the magnet's vertices")
    rotor = snapped
    # Keep only winding and insulation from the current builder.
    old = motor._get_2d_polygons_built(0.0)
    attrs = {key: getattr(motor, key) for key in _ATTRS}
    sleeve_t = float(p.get("sleeve_thickness", 0) or 0)
    far_r = float(p.get("outer_air_factor", 1.3)) * outer_r
    if not 0 <= shaft_ir < rotor_ir < rotor_or <= rotor_or + sleeve_t < inner_r < outer_r < far_r:
        raise SectionError("section radii are not nested")
    period = math.lcm(slots // 2, poles)
    count = math.ceil(256 / period) * period
    shaft = shaft_from_bore(rotor, _ring(0, shaft_ir, count) if shaft_ir else None,
                            rotor_ir, max(1e-8, outer_r * 1e-9))
    sleeve = _ring(rotor_or, rotor_or + sleeve_t, count) if sleeve_t else None
    rotor = rotate(rotor, angle, origin=(0, 0))
    magnets = [rotate(m, angle, origin=(0, 0)) for m in magnets]
    shaft = rotate(shaft, angle, origin=(0, 0))
    if sleeve is not None:
        sleeve = rotate(sleeve, angle, origin=(0, 0))
    rotating = unary_union([rotor, shaft] + magnets + ([sleeve] if sleeve else []))
    if rotor.intersection(shaft).area > 1e-8 or rotating.intersection(stator).area > 1e-8:
        raise SectionError("rotating solids overlap shaft or stator")
    if any(stator.intersection(coil).area > 1e-8 for coil in old["coils"]):
        raise SectionError("winding rule places copper inside model stator iron")
    mid = (rotor_or + sleeve_t + inner_r) / 2
    in_disk = _ring(0, mid, count)
    in_band = in_disk.difference(rotating)
    out_band = _ring(0, far_r, count).difference(in_disk).difference(unary_union([stator] + old["coils"]))
    air_gap = _ring(rotor_or + sleeve_t, inner_r, count)
    for name, geom in (("shaft", shaft), ("in_band", in_band), ("out_band", out_band), ("air_gap", air_gap)):
        _shape(geom, name)
    output = dict(old)
    output.update(stator=stator,
                  magnets=[(geom, -1 if i % 2 == 0 else 1) for i, geom in enumerate(magnets)],
                  rotor=rotor, shaft=shaft, sleeve=sleeve,
                  sleeve_r_mm=[rotor_or, rotor_or + sleeve_t] if sleeve else None,
                  air_gap=air_gap, in_band=in_band, out_band=out_band,
                  mid_r_mm=mid, r_outer_boundary_mm=far_r)
    result = conform({key: output[key] for key in _KEYS}, 2 * outer_r)
    if sleeve is not None:
        check_sleeve_contact(result["rotor"], result["sleeve"], rotor_or,
                             max(1e-8, outer_r * 1e-9))
    return result, attrs


def _at_angle(output, angle, parameters):
    from shapely.affinity import rotate
    from shapely.ops import unary_union
    from .solidcraft_section_topology import conform
    if angle % 360 == 0:
        return output
    result = _fresh(output)
    for key in ("rotor", "shaft", "sleeve"):
        if result[key] is not None:
            result[key] = rotate(result[key], angle, origin=(0, 0))
    result["magnets"] = [(rotate(g, angle, origin=(0, 0)), polarity)
                         for g, polarity in output["magnets"]]
    period = math.lcm(int(parameters["num_slots"]) // 2, int(parameters["num_poles"]))
    count = math.ceil(256 / period) * period
    solids = [result["rotor"], result["shaft"]] + [g for g, _ in result["magnets"]]
    if result["sleeve"] is not None:
        solids.append(result["sleeve"])
    result["in_band"] = _ring(0, result["mid_r_mm"], count).difference(unary_union(solids))
    return conform(result, 2 * float(parameters["stator_outer_radius"]))


def build_section(motor, model, parameters, spec, rotor_angle_deg=0.0, backend=None, cli=None):
    """Return full polygon contract, or refuse a failed selected model."""
    if not isinstance(parameters, Mapping) or not isinstance(spec, Mapping):
        raise SectionError("section parameters and spec must be mappings")
    path = Path(model)
    if not path.is_file():
        raise SectionError("SolidCraft model file is missing")
    try:
        from . import solidcraft as program
        actual_version = getattr(backend, "program", program).version(cli)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if spec.get("model_sha256") and spec["model_sha256"] != digest:
            raise ValueError("model differs from the selected version hash")
        angle = float(rotor_angle_deg)
        if not math.isfinite(angle):
            raise ValueError("rotor angle must be finite")
        key = hashlib.sha256(json.dumps([digest, parameters, motor.parameters, spec,
                                         cli, actual_version,
                                         id(backend) if backend is not None else "step"],
                                        sort_keys=True, allow_nan=False).encode()).hexdigest()
    except Exception as exc:
        raise SectionError("invalid section input: %s" % exc) from exc
    with _LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            _CACHE.move_to_end(key)
    if cached is None:
        try:
            result, attrs = _build(motor, str(path), dict(parameters), spec, 0.0,
                                   backend, cli, actual_version, digest)
        except SectionError:
            raise
        except Exception as exc:
            raise SectionError("SolidCraft section failed: %s" % exc) from exc
        with _LOCK:
            _CACHE[key] = (result, attrs)
            while len(_CACHE) > 8:
                _CACHE.popitem(last=False)
    else:
        result, attrs = cached
    for name, value in attrs.items():
        setattr(motor, name, value)
    try:
        return _fresh(_at_angle(result, angle, motor.parameters))
    except Exception as exc:
        raise SectionError("rotated section topology failed: %s" % exc) from exc


def clear_cache():
    """Clear the bounded cache between server comparison cases."""
    with _LOCK:
        _CACHE.clear()
