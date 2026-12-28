"""Validate 3-D heat sources before using the established thermal solve."""
from __future__ import annotations

import math
from typing import Any, Mapping

EM_TERMS = (
    "copper_dc_slot", "copper_ac_slot", "copper_dc_end", "copper_ac_end",
    "stator_iron", "rotor_iron", "magnets", "shaft", "sleeve",
    "bolts", "covers",
)
MECHANICAL_TERMS = ("bearing", "air")
ALL_TERMS = EM_TERMS + MECHANICAL_TERMS
MAP_KEYS = ("vertices", "triangles", "domain_per_tri", "loss_density_per_tri")


class CoupledSourceError(ValueError):
    """A 3-D loss cannot be represented or checked by the thermal model."""


def loss_ledger(values: Mapping[str, Any]) -> dict[str, float]:
    """Require every named whole-machine loss in watts; never fold or omit one."""
    if not isinstance(values, Mapping):
        raise CoupledSourceError("3-D loss ledger is absent")
    missing = set(EM_TERMS) - set(values)
    unknown = set(values) - set(ALL_TERMS)
    if missing or unknown:
        raise CoupledSourceError("3-D loss ledger missing %s; unknown %s" %
                                 (sorted(missing), sorted(unknown)))
    out = {}
    for key, value in values.items():
        if isinstance(value, bool):
            raise CoupledSourceError("%s is not a watt value" % key)
        try:
            amount = float(value)
        except (TypeError, ValueError) as exc:
            raise CoupledSourceError("%s is not a watt value" % key) from exc
        if not math.isfinite(amount) or amount < 0:
            raise CoupledSourceError("%s must be finite and nonnegative" % key)
        out[key] = amount
    return out


def thermal_projection(payload: Mapping[str, Any], ledger: Mapping[str, float]) -> dict[str, Any]:
    """Accept only an explicit conservative projection with represented nodes."""
    if not isinstance(payload, Mapping):
        raise CoupledSourceError("3-D thermal projection is absent")
    missing = [key for key in MAP_KEYS if key not in payload]
    if missing:
        raise CoupledSourceError("3-D thermal projection lacks %s" % missing)
    n_tri = len(payload["triangles"])
    if not n_tri or len(payload["domain_per_tri"]) != n_tri or len(payload["loss_density_per_tri"]) != n_tri:
        raise CoupledSourceError("3-D thermal projection has mismatched triangle losses")
    if not len(payload["vertices"]):
        raise CoupledSourceError("3-D thermal projection has no vertices")
    vertices = payload["vertices"]
    for tri in payload["triangles"]:
        if len(tri) != 3 or len(set(int(i) for i in tri)) != 3:
            raise CoupledSourceError("3-D thermal projection has a degenerate triangle")
        if any(int(i) < 0 or int(i) >= len(vertices) for i in tri):
            raise CoupledSourceError("3-D thermal projection has an invalid triangle index")
        a, b, c = (vertices[int(i)] for i in tri)
        area_twice = ((float(b[0]) - float(a[0])) * (float(c[1]) - float(a[1]))
                      - (float(b[1]) - float(a[1])) * (float(c[0]) - float(a[0])))
        if not math.isfinite(area_twice) or abs(area_twice) < 1e-18:
            raise CoupledSourceError("3-D thermal projection has a degenerate triangle")
    for density in payload["loss_density_per_tri"]:
        try:
            value = float(density)
        except (TypeError, ValueError) as exc:
            raise CoupledSourceError("3-D thermal projection has invalid density") from exc
        if not math.isfinite(value) or value < 0:
            raise CoupledSourceError("3-D thermal projection has invalid density")
    nodes = payload.get("represented_loss_nodes_W")
    if not isinstance(nodes, Mapping):
        raise CoupledSourceError("3-D thermal projection lacks node heat accounting")
    for key in EM_TERMS:
        if key not in nodes:
            raise CoupledSourceError("3-D thermal projection does not account for %s" % key)
        try:
            projected = float(nodes[key])
        except (TypeError, ValueError) as exc:
            raise CoupledSourceError("3-D thermal projection has invalid %s" % key) from exc
        if not math.isfinite(projected) or abs(projected - ledger[key]) > max(1e-8, ledger[key] * 1e-6):
            raise CoupledSourceError("3-D thermal projection changes %s heat" % key)
    if not payload.get("end_turns_in_slot"):
        raise CoupledSourceError("end turn heat destination must be stated")
    return dict(payload)


def heat_balance(ledger: Mapping[str, float], budget: Mapping[str, Any]) -> dict[str, float]:
    """Check independent source watts against the solved external outflows."""
    if not isinstance(budget, Mapping):
        raise CoupledSourceError("thermal heat budget is absent")
    heat_in = sum(ledger.values())
    for key in ("losses_total_W", "heat_to_surroundings_W"):
        if key not in budget:
            raise CoupledSourceError("thermal heat budget lacks %s" % key)
    model_in = float(budget["losses_total_W"])
    heat_out = float(budget["heat_to_surroundings_W"])
    if any(not math.isfinite(v) for v in (heat_in, model_in, heat_out)):
        raise CoupledSourceError("thermal heat budget is not finite")
    err = max(abs(heat_in - model_in), abs(heat_in - heat_out)) / max(heat_in, 1e-9)
    if err > 0.005:
        raise CoupledSourceError("heat balance exceeds 0.5%%: %.4f%%" % (100 * err))
    return {"ok": True, "losses_in_W": heat_in, "model_input_W": model_in,
            "heat_out_W": heat_out, "relative_error": err, "limit": 0.005}


def deposited_heat(ledger: Mapping[str, float], budget: Mapping[str, Any]) -> dict[str, float]:
    """Check where the thermal solve actually integrated each source."""
    tags = budget.get("deposited_by_tag_W")
    if not isinstance(tags, Mapping):
        raise CoupledSourceError("thermal solve has no integrated heat by domain")
    def measured(*numbers: int) -> float:
        return sum(float(tags.get(number, tags.get(str(number), 0.0))) for number in numbers)

    expected = {
        "winding": sum(ledger[k] for k in ("copper_dc_slot", "copper_ac_slot",
                                             "copper_dc_end", "copper_ac_end")),
        "stator": ledger["stator_iron"], "rotor": ledger["rotor_iron"],
        "magnets": ledger["magnets"], "shaft": ledger["shaft"]
        + float(budget["bearing_in_map_W"]) + float(budget["added_shaft_W"]),
        "sleeve": ledger["sleeve"],
    }
    actual = {"winding": measured(2), "stator": measured(1),
              "rotor": measured(5), "magnets": measured(4, 44),
              "shaft": measured(6), "sleeve": measured(11)}
    for name in expected:
        limit = max(1e-6, abs(expected[name]) * 0.005)
        if not math.isfinite(actual[name]) or abs(expected[name] - actual[name]) > limit:
            raise CoupledSourceError("thermal projection misplaced %s heat" % name)
    return actual
