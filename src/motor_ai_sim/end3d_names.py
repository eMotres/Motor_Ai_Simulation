"""Which 3-D factor a number carries, in the words every page and export prints beside it.

The applied flux factor of a machine is either the factor of the flux LINKED BY THE COILS (``end3d.k_flux_applied`` =
``"k_link"``) or the mean gap field inside the stack, which stands in for it while the linkage of the sheet is not computed and
reads 1 to 4 % low.  The rule itself lives in ``end3d_factors``; the readers (report, datasheet, passport, comparison, catalogue)
take its names from here, so a page also works where that rule is not installed: then every factor is the gap field, which is the
truth there."""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from motor_ai_sim import end3d_factors as _E

#: ``end3d.k_flux_applied`` of the flux linked by the coils
APPLIED_LINK = "k_link"
#: the ``torque_basis`` that goes with it
BASIS_LINK = getattr(_E, "BASIS_LINK", "3-D, linked flux")

LINKED = "flux linked by the coils"
GAP = "mean gap field inside the stack (linked flux not computed)"


def is_linked(end3d: Any) -> bool:
    """True when the applied flux factor of the block is that of the flux linked by the coils."""
    return isinstance(end3d, Mapping) and str(end3d.get("k_flux_applied") or "") == APPLIED_LINK


def factor_name(end3d: Any) -> str:
    """What the applied flux factor of this block is."""
    e = end3d if isinstance(end3d, Mapping) else {}
    if _E.accepted_factor(e.get("k_flux"), "k_flux") is None:
        return "none (2-D)"
    return LINKED if is_linked(e) else GAP


def linked_passport(outer: Any) -> Any:
    """A stored motor passport read by today's rule (``end3d_factors.linked_passport``); the passport itself without the rule."""
    rule = getattr(_E, "linked_passport", None)
    return outer if rule is None else rule(outer)


def linked_factor(geo: Mapping[str, Any], end3d: Mapping[str, Any], stack_mm: float) -> Optional[Dict[str, Any]]:
    """``{"k", "end_length_mm", "source"}`` of the flux linked by the coils at this stack, or None (no linkage of the sheet)."""
    end_length, k_link = getattr(_E, "linkage_end_length", None), getattr(_E, "k_link", None)
    d = end_length(dict(geo), dict(end3d)) if end_length and k_link else None
    k = k_link(d["end_length_mm"], stack_mm) if d else None
    return None if k is None else {"k": k, "end_length_mm": d["end_length_mm"], "source": d["source"]}
