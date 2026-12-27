"""Fingerprint of an order: the motor with its geometry and materials, the settings and the version of the solver, all in one number.

The solver counts the same number from the order it was given and writes it into its result; a result that carries another one belongs to something else.  Both sides use this rule:
SHA-256 of the order as JSON with sorted keys and without spaces, its own ``fingerprint`` left out.  Standard library only.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping


def of_order(spec: Mapping[str, Any]) -> str:
    text = json.dumps({k: v for k, v in spec.items() if k != "fingerprint"}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()
