"""Per-request loss source used by the shared coupled temperature loop.

The default value is ``None``; therefore the existing 2-D calls are unchanged.
An alternate field solver installs a source for the lifetime of one request.
The source owns its mesh and persistence policy and returns the same dictionaries
the loop already consumes.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional, Protocol


class CoupledLossSource(Protocol):
    """Small seam between the temperature loop and an electromagnetic solver."""

    def solve_em(self, *, body: Dict[str, Any], coil_temp_c: float,
                 magnet_temp_c: Optional[float], inverter: Any = None,
                 controller: Any = None, fresh: bool = False,
                 ledger: bool = False) -> Dict[str, Any]: ...

    def solve_thermal(self, *, body: Dict[str, Any], cooling: Dict[str, Any],
                      coil_temp_c: float, magnet_temp_c: Optional[float],
                      rpm: float, bearing_temp_c: Optional[float],
                      em: Dict[str, Any]) -> Optional[Dict[str, Any]]: ...

    def check_cancelled(self, body: Dict[str, Any]) -> None: ...


_CURRENT: contextvars.ContextVar[Optional[CoupledLossSource]] = (
    contextvars.ContextVar("coupled_loss_source", default=None))


def current() -> Optional[CoupledLossSource]:
    return _CURRENT.get()


def active() -> bool:
    return _CURRENT.get() is not None


def run_with_source(source: CoupledLossSource, body: Dict[str, Any],
                    authorization: Optional[str] = None) -> Dict[str, Any]:
    """Use the established loop without filing a 2-D duty or last result."""
    from motor_ai_sim import run_recording
    from motor_ai_sim.routes.coupled import _run

    token = run_recording.suppress()
    try:
        with installed(source):
            return _run(dict(body), authorization)
    finally:
        run_recording.restore(token)


@contextmanager
def installed(source: CoupledLossSource) -> Iterator[None]:
    token = _CURRENT.set(source)
    try:
        yield
    finally:
        _CURRENT.reset(token)
