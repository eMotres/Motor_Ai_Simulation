"""Which machines name a catalogue card — the "used by" list.

A walk over every die the caller's catalog shows (``family._iter_die_entries``:
his workspace, the published dies and the shared catalog - a walk of the
workspace alone said "no machine" for a card the shared motors use), looking at
the two places a configuration yaml names a card:

* ``bearings: {A: {card, grease}, B: {card, grease}}`` — bearings and their
  grease override (lubricant);
* ``controller: {device: <part>}`` — the power device.

Read-only, and a yaml that does not parse is skipped, never fatal: the list is
a navigation aid, not a gate.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


def _refs(cfg: Dict[str, Any]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {"bearing": [], "lubricant": [], "device": []}
    b = cfg.get("bearings")
    if isinstance(b, dict):
        for end in ("A", "B"):
            e = b.get(end)
            if isinstance(e, dict):
                if e.get("card"):
                    out["bearing"].append(str(e["card"]))
                if e.get("grease"):
                    out["lubricant"].append(str(e["grease"]))
    c = cfg.get("controller")
    if isinstance(c, dict) and c.get("device"):
        out["device"].append(str(c["device"]))
    return out


def used_by(kind: str, card_id: str,
            visible: Optional[Callable[[str, str, Path, str], bool]] = None) -> List[Dict[str, Any]]:
    """``visible(die, configuration, file, layer)`` decides what may be named (the route's access rule)."""
    from motor_ai_sim import fscache
    from motor_ai_sim.routes import family as fam
    hits: List[Dict[str, Any]] = []
    for die in fam._iter_die_entries():
        for f in sorted(Path(die["dir"]).glob("*.yaml")):
            if f.name == "die.yaml" or (visible is not None and not visible(die["name"], f.stem, f, die["layer"])):
                continue
            try:
                cfg = fscache.read_yaml(f, copy_=False) or {}
            except Exception:                                 # noqa: BLE001
                continue
            if not isinstance(cfg, dict):
                continue
            refs = _refs(cfg).get(kind) or []
            n = refs.count(card_id)
            if n:
                hits.append({"die": die["name"],
                             "config": f.stem,
                             "count": n,
                             "where": ("bearings" if kind != "device"
                                       else "controller")})
    return hits
