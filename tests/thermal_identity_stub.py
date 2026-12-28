"""Complete synthetic provenance for route tests whose solver is mocked."""
from __future__ import annotations

from copy import deepcopy


def patch_identity_context(monkeypatch, *, fingerprint="synthetic-fp"):
    from motor_ai_sim import thermal_map_identity as identity
    from motor_ai_sim.routes import thermal

    monkeypatch.setattr(thermal, "_live_fingerprint", lambda *a, **k: fingerprint)
    monkeypatch.setattr(identity, "effective_bearing_identity", lambda raw: {
        "raw": deepcopy(raw), "assignment": deepcopy(raw),
        "cards": {}, "lubricants": {},
    })
    monkeypatch.setattr(identity, "effective_material_identity", lambda **kw: {
        "assignment": {"stator_core": "synthetic material"},
        "cards": {"stator_core": {"k": 20.0}}, "insulation": {},
        "slot_k": float(kw.get("slot_k") or 0.0),
    })
    return identity
