"""Validate the separate thermal record of a finished coupled 3-D run."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping

from .coupled_thermal import CoupledSourceError, heat_balance, loss_ledger


def validate_record(doc: Mapping[str, Any], thermal: Mapping[str, Any]) -> dict[str, Any]:
    """Reject an incomplete field or thermal pair before it is shown or stored."""
    if doc.get("solve_type") != "coupled":
        return {}
    ref = doc.get("thermal")
    if not isinstance(ref, Mapping) or ref.get("file") != "thermal.json":
        raise ValueError("coupled run has no thermal sidecar")
    if not isinstance(thermal, Mapping) or not isinstance(thermal.get("field"), dict):
        raise ValueError("coupled thermal map is absent")
    verdict = thermal.get("coupling")
    if not isinstance(verdict, dict) or not (verdict.get("converged") is True or verdict.get("mode") == "limited"):
        raise ValueError("coupled temperatures did not converge")
    if thermal.get("solve_to") == "continuous":
        rating = thermal.get("continuous_rating")
        if not isinstance(rating, dict) or rating.get("verified") is not True or rating.get("record_is_s1") is not True:
            raise ValueError("coupled continuous current was not verified")
    if not isinstance(thermal.get("em_summary"), dict) or thermal["em_summary"].get("nonlinear_converged") is not True:
        raise ValueError("coupled final field did not converge")
    retained = thermal.get("retained_state")
    if not isinstance(retained, dict):
        raise ValueError("coupled retained-state record is absent")
    try:
        peak = float(retained["peak_bytes"])
        buffers = retained["buffers"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("coupled retained-state memory accounting is absent") from exc
    if not math.isfinite(peak) or not 0 < peak <= 20_000_000_000 or not isinstance(buffers, dict) or not buffers:
        raise ValueError("coupled retained-state memory is invalid")
    if retained.get("peak_kind") not in ("bounded", "measured"):
        raise ValueError("coupled retained-state peak kind is absent")
    if any(not isinstance(name, str) or not name or not isinstance(size, int) or isinstance(size, bool) or size < 0
           for name, size in buffers.items()) or sum(buffers.values()) > peak:
        raise ValueError("coupled retained-state buffers are invalid")
    if not isinstance(thermal.get("temperatures_C"), dict) or not thermal["temperatures_C"]:
        raise ValueError("coupled temperatures are absent")
    if not isinstance(thermal.get("losses_W"), dict) or not thermal["losses_W"]:
        raise ValueError("coupled loss ledger is absent")
    balance = thermal.get("heat_balance")
    if not isinstance(balance, Mapping):
        raise ValueError("coupled heat balance is absent")
    try:
        named = {k: v for k, v in thermal["losses_W"].items() if k != "external_added_heat"}
        loss_ledger(named)
        if not {"bearing", "air"} <= set(named):
            raise ValueError("coupled mechanical losses are absent")
        incoming, model, outgoing, error = (float(balance[k]) for k in
                                             ("losses_in_W", "model_input_W", "heat_out_W", "relative_error"))
        losses = [float(v) for v in thermal["losses_W"].values()]
        ledger = sum(losses)
        temperatures = [float(v) for v in thermal["temperatures_C"].values()]
    except (KeyError, TypeError, ValueError, CoupledSourceError) as exc:
        raise ValueError("coupled heat balance is incomplete") from exc
    if not all(math.isfinite(x) for x in (incoming, model, outgoing, error, ledger, *losses, *temperatures)):
        raise ValueError("coupled heat balance is not finite")
    if incoming < 0 or outgoing < 0 or any(v < 0 for v in losses) or error < 0 or error > 0.005:
        raise ValueError("coupled heat balance exceeds 0.5%")
    try:
        checked = heat_balance(thermal["losses_W"], {"losses_total_W": model,
                                                    "heat_to_surroundings_W": outgoing})
    except CoupledSourceError as exc:
        raise ValueError(str(exc)) from exc
    if abs(checked["losses_in_W"] - incoming) > max(1e-8, incoming * 1e-6) or abs(checked["relative_error"] - error) > 1e-8:
        raise ValueError("coupled heat balance differs from loss ledger")
    balances = thermal.get("balances")
    if not isinstance(balances, list) or not balances:
        raise ValueError("coupled pass heat balances are absent")
    for row in balances:
        if not isinstance(row, dict) or any(k not in row for k in ("losses_in_W", "model_input_W", "heat_out_W", "relative_error")):
            raise ValueError("coupled pass heat balance is incomplete")
        try:
            numbers = [float(row[k]) for k in ("losses_in_W", "model_input_W", "heat_out_W", "relative_error")]
        except (TypeError, ValueError) as exc:
            raise ValueError("coupled pass heat balance is invalid") from exc
        if not all(math.isfinite(v) for v in numbers) or numbers[-1] < 0 or numbers[-1] > 0.005:
            raise ValueError("coupled pass heat balance exceeds 0.5%")
        try:
            checked_pass = heat_balance({"source": numbers[0]},
                                        {"losses_total_W": numbers[1],
                                         "heat_to_surroundings_W": numbers[2]})
        except CoupledSourceError as exc:
            raise ValueError(str(exc)) from exc
        if abs(checked_pass["relative_error"] - numbers[-1]) > 1e-8:
            raise ValueError("coupled pass heat balance is inconsistent")
    if balances[-1] != balance:
        raise ValueError("coupled final heat balance is not the last pass")
    pass_log = thermal.get("pass_log")
    if not isinstance(pass_log, list) or not pass_log or not any(
            row.get("angles") == 96 and row.get("balance") == balance
            for row in pass_log if isinstance(row, dict)):
        raise ValueError("coupled 96-angle pass has no balanced thermal pair")
    if balance != ref.get("heat_balance") or thermal.get("passes") != ref.get("passes"):
        raise ValueError("coupled thermal summary differs from sidecar")
    if not isinstance(thermal.get("passes"), int) or thermal["passes"] < 1:
        raise ValueError("coupled pass count is absent")
    if len(doc.get("states") or []) != 96:
        raise ValueError("coupled final field needs 96 angles")
    if any(len(series) != 96 for series in (doc.get("series") or {}).values()):
        raise ValueError("coupled final curves need 96 angles")
    return thermal


def validate(folder: Path, doc: Mapping[str, Any]) -> dict[str, Any]:
    """Read the sidecar and validate the pair (compatibility wrapper)."""
    if doc.get("solve_type") != "coupled":
        return {}
    ref = doc.get("thermal")
    if not isinstance(ref, Mapping) or ref.get("file") != "thermal.json":
        raise ValueError("coupled run has no thermal sidecar")
    path = Path(folder) / "thermal.json"
    try:
        thermal = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("coupled thermal sidecar cannot be read") from exc
    return validate_record(doc, thermal)
