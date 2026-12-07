"""Non-finite floats out of a JSON answer.

Starlette's JSONResponse renders with ``allow_nan=False``: one inf / nan anywhere in the answer is an HTTP 500 for a solve that finished.  A REJECTED attempt's
diagnostics (the orbit-error estimate of a time-periodic attempt that was refused, then retried) carry such values legitimately; they are "no number", so they
leave as ``None``.  Finite numbers, strings and the shape of the answer are untouched."""
from __future__ import annotations

import functools
import math
from typing import Any

try:
    import numpy as _np
except Exception:                                                                  # pragma: no cover
    _np = None


def finite_json(obj: Any) -> Any:
    """``obj`` with every non-finite float replaced by None (dicts, lists, tuples, numpy scalars / arrays walked; the input is not modified)."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: finite_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [finite_json(v) for v in obj]
    if _np is not None:
        if isinstance(obj, _np.floating):
            return float(obj) if math.isfinite(float(obj)) else None
        if isinstance(obj, _np.ndarray) and obj.dtype.kind == "f":
            return finite_json(obj.tolist())
    return obj


def finite_answer(fn):
    """Route decorator: the dict / list a route returns goes through ``finite_json``; a ready Response object is passed on as it is."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        out = fn(*a, **kw)
        return finite_json(out) if isinstance(out, (dict, list, tuple)) else out
    wrapper.finite_answer = True
    return wrapper
